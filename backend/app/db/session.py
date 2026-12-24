from collections.abc import AsyncGenerator
from time import perf_counter
from typing import Any
from uuid import uuid4

import structlog
from sqlalchemy import bindparam, event, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from ..core.config import settings
from ..monitoring.metrics import DB_QUERY_DURATION, record_db_query

logger = structlog.get_logger(__name__)


def _is_sqlite_url(url: str) -> bool:
    return url.startswith("sqlite")


def get_pg_connect_args(url: str) -> dict[str, Any]:
    """Build asyncpg connect_args, disabling prepared statement caches for PgBouncer transaction pooling."""
    if _is_sqlite_url(url):
        return {"timeout": settings.sqlite_busy_timeout_ms / 1000.0}
    connect_args: dict[str, Any] = {"command_timeout": settings.db_command_timeout_seconds}
    if settings.db_use_pgbouncer:
        # Disable both asyncpg's statement cache and SQLAlchemy asyncpg's prepared statement cache,
        # and randomize statement names so backend connection reuse never raises DuplicatePreparedStatementError.
        connect_args["statement_cache_size"] = (
            0 if settings.db_statement_cache_size is None else settings.db_statement_cache_size
        )
        connect_args["prepared_statement_cache_size"] = 0
        connect_args["prepared_statement_name_func"] = lambda: f"__asyncpg_{uuid4()}__"
    elif settings.db_statement_cache_size is not None:
        connect_args["statement_cache_size"] = settings.db_statement_cache_size
    return connect_args


def _engine_options(url: str) -> dict[str, object]:
    options: dict[str, object] = {
        "echo": settings.db_echo,
        "pool_pre_ping": settings.db_pool_pre_ping,
        "connect_args": get_pg_connect_args(url),
    }
    if not _is_sqlite_url(url):
        if settings.db_use_null_pool:
            # PgBouncer manages pooling; avoid double-pooling and omit QueuePool-only kwargs.
            options["poolclass"] = NullPool
        else:
            options["pool_size"] = settings.db_pool_size
            options["max_overflow"] = settings.db_max_overflow
            options["pool_timeout"] = settings.db_pool_timeout_seconds
            options["pool_recycle"] = settings.db_pool_recycle_seconds
    return options


def _attach_listeners(target_engine: AsyncEngine, url: str) -> None:
    if _is_sqlite_url(url):

        @event.listens_for(target_engine.sync_engine, "connect")
        def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                if settings.sqlite_wal_mode:
                    cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute(f"PRAGMA busy_timeout={int(settings.sqlite_busy_timeout_ms)}")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA temp_store=MEMORY")
                cursor.execute("PRAGMA cache_size=-128000")
                cursor.execute("PRAGMA mmap_size=268435456")
            finally:
                cursor.close()

    if settings.db_query_metrics_enabled:

        @event.listens_for(target_engine.sync_engine, "before_cursor_execute")
        def _before_execute(
            _conn: Any,
            _cursor: Any,
            statement: str,
            _parameters: Any,
            context: Any,
            _executemany: bool,
        ) -> None:
            if context is not None:
                context._query_op = record_db_query(statement)
                context._query_start = perf_counter()
            else:
                record_db_query(statement)

        @event.listens_for(target_engine.sync_engine, "after_cursor_execute")
        def _after_execute(
            _conn: Any,
            _cursor: Any,
            statement: str,
            _parameters: Any,
            context: Any,
            _executemany: bool,
        ) -> None:
            if context is None or not hasattr(context, "_query_start"):
                return
            elapsed = perf_counter() - context._query_start
            op = getattr(context, "_query_op", "OTHER")
            DB_QUERY_DURATION.labels(op).observe(elapsed)
            elapsed_ms = elapsed * 1000.0
            if settings.db_slow_query_ms > 0 and elapsed_ms >= settings.db_slow_query_ms:
                logger.warning(
                    "database.slow_query",
                    operation=op,
                    duration_ms=round(elapsed_ms, 2),
                    statement_prefix=statement.lstrip()[:120],
                )


engine = create_async_engine(settings.database_url, **_engine_options(settings.database_url))
_attach_listeners(engine, settings.database_url)
AsyncSessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

# Optional dedicated PostgreSQL read-replica engine (defaults to primary when unset)
_has_separate_read_replica = bool(
    settings.read_database_url and settings.read_database_url != settings.database_url
)
if _has_separate_read_replica and settings.read_database_url is not None:
    read_engine = create_async_engine(settings.read_database_url, **_engine_options(settings.read_database_url))
    _attach_listeners(read_engine, settings.read_database_url)
    ReadAsyncSessionLocal = async_sessionmaker(bind=read_engine, expire_on_commit=False, autoflush=False)
else:
    read_engine = engine
    ReadAsyncSessionLocal = AsyncSessionLocal

# Lazily built Core SELECT for zero-session-overhead cache-miss lookups
_redirect_core_stmt: Any = None


_SELECT_CODE_PARAM = bindparam("code")


async def fetch_redirect_target_core(short_code: str) -> tuple[int, str, str, bool, Any, bool] | None:
    """Fast Core projection query bypassing AsyncSession/ORM hydration on redirect misses."""
    global _redirect_core_stmt
    if _redirect_core_stmt is None:
        from ..models.url import Link

        tbl = Link.__table__
        _redirect_core_stmt = select(
            tbl.c.id,
            tbl.c.short_code,
            tbl.c.original_url,
            tbl.c.is_active,
            tbl.c.expires_at,
            tbl.c.password_hash.is_not(None).label("has_password"),
        ).where(tbl.c.short_code == _SELECT_CODE_PARAM)
    async with read_engine.connect() as conn:
        row = (await conn.execute(_redirect_core_stmt, {"code": short_code})).one_or_none()
    if row is None:
        return None
    return (int(row[0]), str(row[1]), str(row[2]), bool(row[3]), row[4], bool(row[5]))


def has_read_replica() -> bool:
    return _has_separate_read_replica


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session


async def get_read_db() -> AsyncGenerator[AsyncSession]:
    async with ReadAsyncSessionLocal() as session:
        yield session


def get_pool_stats() -> dict[str, int]:
    pool = engine.sync_engine.pool
    stats: dict[str, int] = {"size": 0, "checked_out": 0, "overflow": 0}
    for attr, key in (("size", "size"), ("checkedout", "checked_out"), ("overflow", "overflow")):
        fn = getattr(pool, attr, None)
        if callable(fn):
            try:
                stats[key] = max(0, int(fn()))
            except Exception:
                stats[key] = 0
    return stats


async def check_database() -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def check_read_database() -> None:
    async with read_engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def close_database() -> None:
    if _has_separate_read_replica:
        await read_engine.dispose()
    await engine.dispose()
