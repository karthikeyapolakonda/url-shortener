"""Regression tests for all 7 real-infrastructure preflight fixes."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.cache import (
    CachedLink,
    CacheInvalidationBus,
    cache_link_entry,
    redis_cache_gateway,
    redis_streams_gateway,
)
from app.core.config import Settings, settings
from app.db import AsyncSessionLocal
from app.db.session import _engine_options, get_pg_connect_args
from app.middleware.rate_limiter import rate_limiter
from app.models import AnalyticsOutbox
from app.services.analytics_service import analytics_buffer
from app.services.auth_service import is_access_jti_revoked, revoke_access_jti
from app.workers.expiration_worker import expiration_worker

_REPO_ROOT = Path(__file__).resolve().parents[3]


def test_pgbouncer_connect_args_and_null_pool_options(monkeypatch: pytest.MonkeyPatch):
    pg_url = "postgresql+asyncpg://postgres:pw@pgbouncer:5432/url_shortener"
    monkeypatch.setattr(settings, "db_use_pgbouncer", True)
    monkeypatch.setattr(settings, "db_use_null_pool", True)
    monkeypatch.setattr(settings, "db_statement_cache_size", None)

    args = get_pg_connect_args(pg_url)
    assert args["statement_cache_size"] == 0
    assert args["prepared_statement_cache_size"] == 0
    name_fn = args["prepared_statement_name_func"]
    names = {name_fn() for _ in range(25)}
    assert len(names) == 25
    assert all(n.startswith("__asyncpg_") for n in names)

    opts = _engine_options(pg_url)
    assert opts["poolclass"] is NullPool
    for forbidden in ("pool_size", "max_overflow", "pool_timeout", "pool_recycle"):
        assert forbidden not in opts

    # Verify SQLAlchemy 2.x accepts the generated options cleanly without opening a socket
    eng = create_async_engine(pg_url, **opts)
    assert isinstance(eng.sync_engine.pool, NullPool)

    # Pooled mode (no NullPool) retains QueuePool sizing arguments
    monkeypatch.setattr(settings, "db_use_null_pool", False)
    pooled_opts = _engine_options(pg_url)
    assert "poolclass" not in pooled_opts
    assert pooled_opts["pool_size"] == settings.db_pool_size
    assert pooled_opts["max_overflow"] == settings.db_max_overflow

    # Explicit statement_cache_size override is honored even when PgBouncer is disabled
    monkeypatch.setattr(settings, "db_use_pgbouncer", False)
    monkeypatch.setattr(settings, "db_statement_cache_size", 32)
    assert get_pg_connect_args(pg_url)["statement_cache_size"] == 32


def test_redis_url_separation_and_fallback():
    s_default = Settings(
        _env_file=None,
        redis_url="redis://legacy:6379/0",
        redis_cache_url=None,
        redis_streams_url=None,
    )
    assert s_default.effective_redis_cache_url == "redis://legacy:6379/0"
    assert s_default.effective_redis_streams_url == "redis://legacy:6379/0"

    s_split = Settings(
        _env_file=None,
        redis_url="redis://legacy:6379/0",
        redis_cache_url="redis://redis-cache:6379/0",
        redis_streams_url="redis://redis-streams:6379/0",
    )
    assert s_split.effective_redis_cache_url == "redis://redis-cache:6379/0"
    assert s_split.effective_redis_streams_url == "redis://redis-streams:6379/0"

    # Single hosted Redis instance (only REDIS_CACHE_URL set) must not fall back to localhost
    s_single = Settings(
        _env_file=None,
        redis_cache_url="rediss://default:tok@example.upstash.io:6379",
        redis_streams_url=None,
    )
    assert s_single.effective_redis_cache_url == "rediss://default:tok@example.upstash.io:6379"
    assert s_single.effective_redis_streams_url == "rediss://default:tok@example.upstash.io:6379"


def test_asyncpg_database_url_normalizes_neon_and_render_params():
    s_neon = Settings(
        _env_file=None,
        database_url="postgres://user:pass%401@ep-cool.neon.tech/neondb?sslmode=require&channel_binding=require",
        read_database_url="postgresql://ro:pw@ep-ro.neon.tech/neondb?sslmode=require&channel_binding=prefer",
    )
    assert s_neon.database_url == "postgresql+asyncpg://user:pass%401@ep-cool.neon.tech/neondb?ssl=require"
    assert s_neon.read_database_url == "postgresql+asyncpg://ro:pw@ep-ro.neon.tech/neondb?ssl=require"
    assert "channel_binding" not in s_neon.database_url
    assert "sslmode" not in s_neon.database_url

    s_sqlite = Settings(_env_file=None, database_url="sqlite+aiosqlite:///./local.db", read_database_url="")
    assert s_sqlite.database_url == "sqlite+aiosqlite:///./local.db"


async def test_redis_cache_and_streams_gateways_isolated(monkeypatch: pytest.MonkeyPatch):
    assert redis_cache_gateway is not redis_streams_gateway
    assert redis_cache_gateway.name == "cache"
    assert redis_streams_gateway.name == "streams"

    # Key isolation between gateways
    await redis_cache_gateway.set("iso:k", "cache-val", 60)
    assert await redis_cache_gateway.get("iso:k") == "cache-val"
    assert await redis_streams_gateway.get("iso:k") is None

    # Cache, rate limiter, JWT revocation, and expiration lock use redis_cache_gateway
    await cache_link_entry(
        CachedLink(
            link_id=1,
            short_code="iso1",
            original_url="https://example.com/iso",
            is_active=True,
            expires_at_ts=None,
        )
    )
    assert await redis_cache_gateway.get("url:v1:link:iso1") is not None
    assert await redis_streams_gateway.get("url:v1:link:iso1") is None

    fake_req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    await rate_limiter.check("redirect", fake_req)  # type: ignore[arg-type]
    assert await redis_cache_gateway.get("rate:v1:redirect:ip:127.0.0.1") == 1
    assert await redis_streams_gateway.get("rate:v1:redirect:ip:127.0.0.1") is None

    await revoke_access_jti("jti-iso-1", 120)
    assert await is_access_jti_revoked("jti-iso-1") is True
    assert await redis_streams_gateway.exists("auth:v1:revoked_jti:jti-iso-1") is False

    # Verify expiration worker lock targets cache gateway when not in memory mode
    monkeypatch.setattr(settings, "redis_cache_url", "redis://redis-cache:6379/0")
    with (
        patch.object(redis_cache_gateway, "acquire_lock", new=AsyncMock(return_value=True)) as cache_lock,
        patch.object(redis_streams_gateway, "acquire_lock", new=AsyncMock(return_value=False)) as streams_lock,
    ):
        assert await expiration_worker._try_acquire_leader() is True
        cache_lock.assert_awaited_once()
        streams_lock.assert_not_awaited()
    monkeypatch.setattr(settings, "redis_cache_url", "memory://")
    redis_cache_gateway.reset_for_tests()

    # Analytics Streams routes to redis_streams_gateway even if redis_cache_gateway is failing/open
    settings.analytics_backend = "streams"
    settings.analytics_delivery_policy = "durable"
    failing_cache = AsyncMock()
    failing_cache.get = AsyncMock(side_effect=ConnectionError("cache down"))
    redis_cache_gateway._client = failing_cache
    for _ in range(settings.redis_circuit_breaker_threshold):
        with pytest.raises(ConnectionError):
            await redis_cache_gateway.get("boom")
    assert redis_cache_gateway.circuit_state == "open"
    assert redis_streams_gateway.circuit_state == "closed"

    ok = await analytics_buffer.ingest_event(
        link_id=None,
        short_code="iso1",
        ip_address="10.0.0.5",
        user_agent="ua",
        referer=None,
        event_id="iso-stream-1",
    )
    assert ok is True
    assert await redis_streams_gateway.xlen(settings.analytics_stream_key) == 1

    # Streams outage falls back to durable outbox
    with patch.object(redis_streams_gateway, "xadd", new=AsyncMock(side_effect=ConnectionError("streams down"))):
        ok_fb = await analytics_buffer.ingest_event(
            link_id=None,
            short_code="iso1",
            ip_address="10.0.0.5",
            user_agent="ua",
            referer=None,
            event_id="iso-outbox-fb-1",
        )
    assert ok_fb is True
    async with AsyncSessionLocal() as db:
        outbox_row = (
            await db.execute(select(AnalyticsOutbox).where(AnalyticsOutbox.event_id == "iso-outbox-fb-1"))
        ).scalar_one_or_none()
        assert outbox_row is not None


async def test_analytics_consumer_identity_and_multi_worker_xautoclaim():
    default_s = Settings(_env_file=None)
    assert socket.gethostname() in default_s.analytics_consumer_name
    assert str(os.getpid()) in default_s.analytics_consumer_name

    s1 = Settings(_env_file=None, analytics_consumer_name="analytics-worker-1")
    s2 = Settings(_env_file=None, analytics_consumer_name="analytics-worker-2")
    assert s1.analytics_consumer_name == "analytics-worker-1"
    assert s2.analytics_consumer_name == "analytics-worker-2"
    assert s1.analytics_consumer_name != s2.analytics_consumer_name

    stream = "stream:test:multi_consumer"
    group = "cg_multi"
    await redis_streams_gateway.xgroup_create(stream, group)
    for i in range(4):
        await redis_streams_gateway.xadd(stream, {"event_id": f"e-{i}"})

    got_1 = await redis_streams_gateway.xreadgroup(stream, group, "analytics-worker-1", count=2)
    got_2 = await redis_streams_gateway.xreadgroup(stream, group, "analytics-worker-2", count=2)
    ids_1 = {e[0] for e in got_1}
    ids_2 = {e[0] for e in got_2}
    assert len(ids_1) == 2 and len(ids_2) == 2 and ids_1.isdisjoint(ids_2)

    # Simulate worker-1 crashing with 2 unacked entries; worker-2 reclaims them via XAUTOCLAIM
    await redis_streams_gateway.xack(stream, group, list(ids_2))
    reclaimed = await redis_streams_gateway.xautoclaim(stream, group, "analytics-worker-2", min_idle_ms=0, count=10)
    assert {e[0] for e in reclaimed} == ids_1
    await redis_streams_gateway.xack(stream, group, [e[0] for e in reclaimed])
    assert await redis_streams_gateway.xpending_count(stream, group) == 0


def test_pubsub_socket_timeout_validation_and_client_config(monkeypatch: pytest.MonkeyPatch):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, redis_pubsub_poll_timeout_seconds=2.0, redis_pubsub_socket_timeout_seconds=2.0)

    monkeypatch.setattr(settings, "redis_cache_url", "memory://")
    assert redis_cache_gateway.create_pubsub_client() is None

    monkeypatch.setattr(settings, "redis_cache_url", "redis://redis-cache:6379/0")
    monkeypatch.setattr(settings, "redis_pubsub_poll_timeout_seconds", 1.0)
    monkeypatch.setattr(settings, "redis_pubsub_socket_timeout_seconds", 5.0)
    client = redis_cache_gateway.create_pubsub_client()
    assert client is not None
    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == 5.0
    assert kwargs["socket_connect_timeout"] == settings.redis_connect_timeout_seconds
    assert kwargs["health_check_interval"] == 30


async def test_pubsub_idle_poll_no_reconnect_and_backoff_recovery(monkeypatch: pytest.MonkeyPatch):
    bus = CacheInvalidationBus()
    active_bus = bus
    evicted: list[str] = []
    bus._evict_callback = evicted.extend

    poll_calls = 0

    class _FakePubSub:
        def __init__(self, fail_once: bool = False) -> None:
            self.fail_once = fail_once
            self.unsubscribed = False
            self.closed = False

        async def subscribe(self, _channel: str) -> None:
            return None

        async def get_message(self, ignore_subscribe_messages: bool = True, timeout: float = 1.0):
            nonlocal poll_calls
            poll_calls += 1
            assert timeout == settings.redis_pubsub_poll_timeout_seconds
            if self.fail_once:
                raise ConnectionError("transient drop")
            if poll_calls == 1:
                return None  # normal idle timeout
            if poll_calls == 2:
                return {"data": json.dumps({"origin": "peer-node", "codes": ["abc123"]})}
            active_bus._stop_event.set()
            return None

        async def unsubscribe(self, _channel: str) -> None:
            self.unsubscribed = True

        async def aclose(self) -> None:
            self.closed = True

    class _FakeClient:
        def __init__(self, ps: _FakePubSub) -> None:
            self._ps = ps
            self.closed = False

        def pubsub(self) -> _FakePubSub:
            return self._ps

        async def aclose(self) -> None:
            self.closed = True

    # Phase 1: idle None poll causes zero reconnects and receives peer invalidation
    ps_ok = _FakePubSub(fail_once=False)
    cli_ok = _FakeClient(ps_ok)
    monkeypatch.setattr(redis_cache_gateway, "create_pubsub_client", lambda: cli_ok)
    await bus._listen_loop()
    assert bus._reconnects == 0
    assert evicted == ["abc123"]
    assert ps_ok.unsubscribed and ps_ok.closed and cli_ok.closed

    # Phase 2: transport errors trigger exponential backoff and reset on reconnect
    bus2 = CacheInvalidationBus()
    active_bus = bus2
    bus2._evict_callback = evicted.extend
    clients: list[_FakeClient] = []
    sleeps: list[float] = []
    attempt = 0

    def _factory():
        nonlocal attempt
        attempt += 1
        ps = _FakePubSub(fail_once=attempt <= 2)
        c = _FakeClient(ps)
        clients.append(c)
        return c

    async def _fake_wait_for(coro, timeout: float):
        coro.close()
        sleeps.append(timeout)
        raise TimeoutError

    poll_calls = 0
    monkeypatch.setattr(redis_cache_gateway, "create_pubsub_client", _factory)
    monkeypatch.setattr(asyncio, "wait_for", _fake_wait_for)
    await bus2._listen_loop()
    assert bus2._reconnects == 2
    assert sleeps == [0.5, 1.0]
    assert all(c.closed for c in clients)


def test_compose_monitoring_and_pgbouncer_static_invariants():
    compose = yaml.safe_load((_REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]

    # Issue 4: one-shot migrate runs before API and workers, directly against postgres:5432
    mig = services["migrate"]
    assert mig["restart"] == "no"
    assert "@postgres:5432/" in mig["environment"]["DATABASE_URL"]
    assert "alembic upgrade head" in " ".join(mig["command"])
    for dep_svc in ("api", "analytics-worker-1", "analytics-worker-2", "cleanup-worker"):
        assert services[dep_svc]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert "alembic upgrade head" not in services["api"]["command"]

    # Issue 2: separate Redis Cache & Streams URLs and policies
    assert "allkeys-lru" in services["redis-cache"]["command"]
    assert "noeviction" in services["redis-streams"]["command"]
    assert "--appendonly yes" in services["redis-streams"]["command"]
    assert services["api"]["environment"]["REDIS_CACHE_URL"] == "redis://redis-cache:6379/0"
    assert services["api"]["environment"]["REDIS_STREAMS_URL"] == "redis://redis-streams:6379/0"

    # Issue 3: unique explicit consumer names (no replicas: 2 collision)
    assert "deploy" not in services["analytics-worker-1"]
    assert (
        services["analytics-worker-1"]["environment"]["ANALYTICS_CONSUMER_NAME"]
        != services["analytics-worker-2"]["environment"]["ANALYTICS_CONSUMER_NAME"]
    )

    # Issue 7: PgBouncer ARM64 image + internal port 5432 mapped to host 6432
    pgb = services["pgbouncer"]
    assert pgb["image"] == "edoburu/pgbouncer:1.22.1-p0"
    assert pgb["environment"]["LISTEN_PORT"] == "5432"
    assert "6432:5432" in pgb["ports"]
    assert "listen_port = 5432" in (_REPO_ROOT / "pgbouncer" / "pgbouncer.ini").read_text(encoding="utf-8")

    # Issue 6: Prometheus scrapes API replicas directly + DB/Redis exporters (not Nginx)
    prom = yaml.safe_load((_REPO_ROOT / "monitoring" / "prometheus.yml").read_text(encoding="utf-8"))
    jobs = {j["job_name"]: j for j in prom["scrape_configs"]}
    assert "dns_sd_configs" in jobs["stub-api"]
    assert jobs["stub-api"]["dns_sd_configs"][0]["names"] == ["api"]
    assert {"postgres", "redis-cache", "redis-streams"}.issubset(jobs.keys())
    for raw_job in jobs.values():
        assert "nginx:80" not in str(raw_job)

    ds = yaml.safe_load(
        (_REPO_ROOT / "monitoring" / "grafana" / "provisioning" / "datasources" / "prometheus.yml").read_text(
            encoding="utf-8"
        )
    )
    assert ds["datasources"][0]["uid"] == "Prometheus"
    for name in ("api_performance.json", "postgresql.json", "redis.json", "analytics_pipeline.json"):
        text = (_REPO_ROOT / "monitoring" / "grafana" / "dashboards" / name).read_text(encoding="utf-8")
        data = json.loads(text)
        assert data["panels"]
        for forbidden_label in ("user_id", "short_code=", "ip_address", "original_url"):
            assert forbidden_label not in text


async def test_outbox_idle_backoff_and_immediate_wake(monkeypatch: pytest.MonkeyPatch):
    from app.services.analytics_service import ClickAnalyticsBuffer

    buf = ClickAnalyticsBuffer()
    monkeypatch.setattr(settings, "analytics_backend", "outbox")
    monkeypatch.setattr(settings, "analytics_flush_interval_ms", 200)
    monkeypatch.setattr(settings, "analytics_outbox_idle_max_ms", 600)

    observed_timeouts: list[float] = []
    calls = 0

    async def fake_process_outbox() -> int:
        nonlocal calls
        calls += 1
        if calls == 5:
            # Simulate a processed batch resetting backoff on the next empty cycle
            return 1
        return 0

    async def fake_wait_idle(timeout_s: float) -> bool:
        observed_timeouts.append(round(timeout_s, 3))
        if len(observed_timeouts) == 3:
            # Simulate local _write_outbox wake resetting backoff early
            return True
        if len(observed_timeouts) >= 6:
            buf._stop_event.set()
        return False

    with monkeypatch.context() as m:
        m.setattr(buf, "process_outbox_once", fake_process_outbox)
        m.setattr(buf, "_wait_outbox_idle", fake_wait_idle)
        await buf._run_loop()
    assert observed_timeouts == [0.2, 0.4, 0.6, 0.2, 0.2, 0.4]

    # Verify real _wait_outbox_idle wakes immediately on pre-set and async _outbox_wake.set()
    buf._stop_event.clear()
    buf._outbox_wake.set()
    assert await buf._wait_outbox_idle(5.0) is True
    assert not buf._outbox_wake.is_set()

    import asyncio

    async def wake_soon() -> None:
        await asyncio.sleep(0.01)
        buf._outbox_wake.set()

    waker = asyncio.create_task(wake_soon())
    assert await buf._wait_outbox_idle(5.0) is True
    await waker
    assert not buf._outbox_wake.is_set()


async def test_redis_gateway_uses_blocking_pool_and_handles_burst_without_max_connections_error(
    monkeypatch: pytest.MonkeyPatch,
):
    """Regression test for CI run 51741756443: 400 concurrent callers on max_connections=100."""
    import asyncio

    import redis.asyncio as aioredis
    from redis.exceptions import MaxConnectionsError

    from app.cache.redis_client import RedisGateway

    monkeypatch.setattr(settings, "redis_cache_url", "redis://127.0.0.1:6379/0")
    gw = RedisGateway(url_getter=lambda: settings.redis_cache_url, name="cache")
    _ = gw.client
    assert isinstance(gw._pool, aioredis.BlockingConnectionPool)
    assert gw._pool.max_connections == settings.redis_max_connections
    assert gw._pool.timeout == max(2.0, settings.redis_socket_timeout_seconds * 2)
    await gw.close()

    class _NoopConn(aioredis.Connection):
        @property
        def is_connected(self) -> bool:
            return True

        async def connect(self) -> None:
            await asyncio.sleep(0)

        async def connect_check_health(self, check_health: bool = True, retry_socket_connect: bool = True) -> None:
            _ = (check_health, retry_socket_connect)
            await asyncio.sleep(0)

        async def can_read(self) -> bool:
            return False

        async def can_read_destructive(self) -> bool:
            return False

        async def check_health(self) -> None:
            return None

        async def disconnect(self, nowait: bool = False) -> None:
            _ = nowait

    async def _run_burst(pool: aioredis.ConnectionPool) -> list[BaseException | None]:
        async def _op() -> None:
            conn = await pool.get_connection()
            try:
                await asyncio.sleep(0.01)
            finally:
                await pool.release(conn)

        return await asyncio.gather(*(_op() for _ in range(400)), return_exceptions=True)

    # Confirm old non-blocking ConnectionPool reproduces MaxConnectionsError at 4x oversubscription
    nb_pool = aioredis.ConnectionPool(connection_class=_NoopConn, max_connections=100)
    nb_res = await _run_burst(nb_pool)
    assert sum(1 for r in nb_res if isinstance(r, MaxConnectionsError)) > 0

    # Confirm BlockingConnectionPool queues cleanly with zero errors across all 400 callers
    b_pool = aioredis.BlockingConnectionPool(connection_class=_NoopConn, max_connections=100, timeout=5.0)
    b_res = await _run_burst(b_pool)
    assert [r for r in b_res if isinstance(r, BaseException)] == []


def test_settings_parses_env_example_with_compose_overrides(monkeypatch: pytest.MonkeyPatch):
    """Regression test for CI run 51764380229: api env_file=./backend/.env.example crashed Settings()."""
    from pathlib import Path

    from app.core.config import Settings

    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    for raw_line in env_example.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        monkeypatch.setenv(key.strip(), value.strip())

    # Apply docker-compose.yml api production overrides
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("STRICT_INFRA_MODE", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://postgres:testpw@pgbouncer:5432/url_shortener")
    monkeypatch.setenv("READ_DATABASE_URL", "")
    monkeypatch.setenv("DB_USE_PGBOUNCER", "true")
    monkeypatch.setenv("DB_USE_NULL_POOL", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("ANALYTICS_IP_HASH_SALT", "y" * 32)
    monkeypatch.setenv("EXPOSE_DEV_TOKENS", "false")

    parsed = Settings(_env_file=None)
    assert parsed.frontend_origins == ["http://localhost:3000"]
    assert parsed.trusted_hosts == ["*"]
    assert parsed.db_statement_cache_size is None
    assert parsed.analytics_consumer_name.startswith("worker-")

    # Verify comma-separated, JSON array, explicit int, and explicit consumer name still work
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://a.example, https://b.example")
    monkeypatch.setenv("TRUSTED_HOSTS", '["api.example.com", "localhost"]')
    monkeypatch.setenv("DB_STATEMENT_CACHE_SIZE", "0")
    monkeypatch.setenv("ANALYTICS_CONSUMER_NAME", "analytics-worker-9")
    parsed_custom = Settings(_env_file=None)
    assert parsed_custom.frontend_origins == ["https://a.example", "https://b.example"]
    assert parsed_custom.trusted_hosts == ["api.example.com", "localhost"]
    assert parsed_custom.db_statement_cache_size == 0
    assert parsed_custom.analytics_consumer_name == "analytics-worker-9"
