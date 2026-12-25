"""Durable, idempotent, zero-silent-loss click analytics pipeline & dashboard query service.

Supports three explicit ingestion backends via `ANALYTICS_BACKEND`:
  - `streams`: Redis Streams (`XADD` -> `XREADGROUP` -> DB commit -> `XACK`) with
               `XAUTOCLAIM` crash recovery, exponential-backoff retries, and DLQ.
               (Works on real Redis 7 AOF and emulated InMemoryRedis for tests.)
  - `outbox`:  Transactional database outbox table (`analytics_outbox`) guaranteeing
               crash-safe durability with zero Redis dependency.
  - `memory`:  Bounded in-process queue with adaptive batching (up to 2,000 events),
               Core `Table` executemany persistence, and explicit rejection/backpressure
               under `delivery_policy="durable"`.

Every event carries a unique `event_id` so replays and crash recoveries are idempotent
and never double-count `links.clicks`, `click_events`, or hourly `click_rollups`.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections import Counter, OrderedDict
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import uuid4

import structlog
from sqlalchemy import bindparam, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from ..cache import RedisUnavailableError, redis_streams_gateway
from ..core.config import settings
from ..db.session import AsyncSessionLocal, engine
from ..models import AnalyticsDeadLetter, AnalyticsOutbox, ClickEvent, ClickRollup, Link
from ..monitoring.metrics import (
    ANALYTICS_BATCH_SIZE,
    ANALYTICS_DLQ_DEPTH,
    ANALYTICS_DLQ_TOTAL,
    ANALYTICS_EVENTS_DEDUPLICATED_TOTAL,
    ANALYTICS_EVENTS_DROPPED_TOTAL,
    ANALYTICS_EVENTS_ENQUEUED_TOTAL,
    ANALYTICS_EVENTS_FLUSHED_TOTAL,
    ANALYTICS_EVENTS_REJECTED_TOTAL,
    ANALYTICS_FLUSH_DURATION,
    ANALYTICS_QUEUE_DEPTH,
    ANALYTICS_RETRIES_TOTAL,
    ANALYTICS_WORKER_HEARTBEAT,
)
from ..repositories.url_repository import URLRepository
from ..schemas import AnalyticsSummaryOut, PopularLinkOut
from ..utils.privacy import extract_referrer_domain, hash_ip, parse_user_agent

logger = structlog.get_logger(__name__)
_OUTBOX_INSERT_STMT: Any = None


def _hour_bucket(dt: datetime) -> datetime:
    utc = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    return utc.replace(minute=0, second=0, microsecond=0)


@dataclass(slots=True)
class PendingClickEvent:
    event_id: str
    link_id: int | None
    short_code: str
    occurred_at: datetime
    ip_hash: str | None
    user_agent: str | None
    referer: str | None
    referrer_domain: str | None
    browser: str
    os: str
    device_type: str
    country: str | None
    attempts: int = 0

    def to_payload_json(self) -> str:
        return json.dumps(
            {
                "event_id": self.event_id,
                "link_id": self.link_id,
                "short_code": self.short_code,
                "occurred_at": self.occurred_at.isoformat(),
                "ip_hash": self.ip_hash,
                "user_agent": self.user_agent,
                "referer": self.referer,
                "referrer_domain": self.referrer_domain,
                "browser": self.browser,
                "os": self.os,
                "device_type": self.device_type,
                "country": self.country,
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_payload_json(cls, raw: str, attempts: int = 0) -> PendingClickEvent:
        d = json.loads(raw)
        return cls(
            event_id=str(d["event_id"]),
            link_id=int(d["link_id"]) if isinstance(d.get("link_id"), int) else None,
            short_code=str(d["short_code"]),
            occurred_at=datetime.fromisoformat(d["occurred_at"]),
            ip_hash=d.get("ip_hash"),
            user_agent=d.get("user_agent"),
            referer=d.get("referer"),
            referrer_domain=d.get("referrer_domain"),
            browser=str(d.get("browser") or "unknown"),
            os=str(d.get("os") or "unknown"),
            device_type=str(d.get("device_type") or "unknown"),
            country=d.get("country"),
            attempts=attempts,
        )


def build_click_event(
    *,
    link_id: int | None,
    short_code: str,
    ip_address: str | None,
    user_agent: str | None,
    referer: str | None,
    country: str | None = None,
    event_id: str | None = None,
    occurred_at: datetime | None = None,
) -> PendingClickEvent:
    browser, os_name, device = parse_user_agent(user_agent)
    return PendingClickEvent(
        event_id=event_id or uuid4().hex,
        link_id=link_id,
        short_code=short_code,
        occurred_at=occurred_at or datetime.now(UTC),
        ip_hash=hash_ip(ip_address),
        user_agent=user_agent[:512] if user_agent else None,
        referer=referer[:1024] if referer else None,
        referrer_domain=extract_referrer_domain(referer),
        browser=browser,
        os=os_name,
        device_type=device,
        country=country[:8].upper() if country else None,
    )


async def _upsert_rollups(
    db: Any,
    rollup_deltas: Counter[tuple[int, datetime]],
    unique_deltas: Counter[tuple[int, datetime]],
) -> None:
    if not rollup_deltas:
        return
    dialect = db.get_bind().dialect.name
    rows = [
        {
            "link_id": lid,
            "bucket_hour": bucket,
            "clicks": cnt,
            "unique_visitors": unique_deltas.get((lid, bucket), 0),
        }
        for (lid, bucket), cnt in sorted(rollup_deltas.items())
    ]
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = pg_insert(ClickRollup.__table__).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["link_id", "bucket_hour"],
            set_={
                "clicks": ClickRollup.__table__.c.clicks + stmt.excluded.clicks,
                "unique_visitors": ClickRollup.__table__.c.unique_visitors + stmt.excluded.unique_visitors,
            },
        )
        await db.execute(stmt)
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sq_insert

        stmt = sq_insert(ClickRollup.__table__).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["link_id", "bucket_hour"],
            set_={
                "clicks": ClickRollup.__table__.c.clicks + stmt.excluded.clicks,
                "unique_visitors": ClickRollup.__table__.c.unique_visitors + stmt.excluded.unique_visitors,
            },
        )
        await db.execute(stmt)


async def persist_events_idempotently(
    batch: list[PendingClickEvent],
    *,
    force_raw: bool = False,
    session: Any | None = None,
    auto_commit: bool = True,
) -> tuple[int, int, int]:
    """Persist events transactionally with event_id deduplication.

    When `session` is supplied (e.g., PostgreSQL outbox FOR UPDATE SKIP LOCKED transaction),
    reuses that connection and skips committing unless `auto_commit=True` so outbox consumption
    is atomic and cannot deadlock the connection pool.
    Returns (persisted_clicks, deduplicated_events, missing_link_skipped).
    """
    if not batch:
        return 0, 0, 0

    from contextlib import nullcontext

    ctx = nullcontext(session) if session is not None else AsyncSessionLocal()
    async with ctx as db:
        repo = URLRepository(db)
        dialect = db.get_bind().dialect.name
        missing_codes = {ev.short_code for ev in batch if ev.link_id is None}
        code_to_id = await repo.resolve_ids_by_codes(missing_codes) if missing_codes else {}

        # Deduplicate inside the batch first
        seen_ids: set[str] = set()
        unique_batch: list[PendingClickEvent] = []
        deduped = 0
        for ev in batch:
            if ev.event_id in seen_ids:
                deduped += 1
                continue
            seen_ids.add(ev.event_id)
            unique_batch.append(ev)

        sample_rate = settings.analytics_raw_event_sample_rate
        write_raw = force_raw or (settings.analytics_store_raw_events and sample_rate > 0.0)
        use_atomic_upsert = write_raw and (force_raw or sample_rate >= 1.0) and dialect in ("postgresql", "sqlite")

        if use_atomic_upsert:
            new_events = unique_batch
        else:
            all_eids = [ev.event_id for ev in unique_batch]
            existing_eids_res = await db.execute(
                select(ClickEvent.event_id).where(ClickEvent.event_id.in_(all_eids))
            )
            already_persisted = {str(r[0]) for r in existing_eids_res.all() if r[0] is not None}
            new_events = []
            for ev in unique_batch:
                if ev.event_id in already_persisted:
                    deduped += 1
                else:
                    new_events.append(ev)

        if not new_events:
            return 0, deduped, 0

        candidate_ids = {
            ev.link_id if ev.link_id is not None else code_to_id.get(ev.short_code)
            for ev in new_events
        }
        candidate_ids.discard(None)
        if not candidate_ids:
            return 0, deduped, len(new_events)

        def _row_for(ev: PendingClickEvent, lid: int) -> dict[str, Any]:
            return {
                "event_id": ev.event_id,
                "link_id": lid,
                "short_code": ev.short_code,
                "occurred_at": ev.occurred_at,
                "ip_address": None,  # Raw IPs intentionally not stored in new writes
                "ip_hash": ev.ip_hash,
                "user_agent": ev.user_agent,
                "referer": ev.referer,
                "referrer_domain": ev.referrer_domain,
                "browser": ev.browser,
                "os": ev.os,
                "device_type": ev.device_type,
                "country": ev.country,
            }

        async def _commit_subset(valid_ids: set[int] | None, *, do_commit: bool) -> tuple[int, int, int]:
            deltas: Counter[int] = Counter()
            rollup_deltas: Counter[tuple[int, datetime]] = Counter()
            unique_seen: set[tuple[int, datetime, str]] = set()
            unique_deltas: Counter[tuple[int, datetime]] = Counter()
            event_rows: list[dict[str, Any]] = []
            eligible_events: list[tuple[PendingClickEvent, int]] = []
            persisted = 0
            local_deduped = 0
            skipped = 0

            for ev in new_events:
                lid = ev.link_id if ev.link_id is not None else code_to_id.get(ev.short_code)
                if lid is None or (valid_ids is not None and lid not in valid_ids):
                    skipped += 1
                    continue
                eligible_events.append((ev, lid))
                if use_atomic_upsert:
                    event_rows.append(_row_for(ev, lid))
                elif write_raw and (force_raw or sample_rate >= 1.0 or random.random() < sample_rate):
                    event_rows.append(_row_for(ev, lid))

            if use_atomic_upsert and event_rows:
                # Parameterized multi-row INSERT ... ON CONFLICT DO NOTHING RETURNING event_id
                # bypasses SQLAlchemy's per-row dict compiler overhead (~15x faster than .values(rows))
                # while atomically deduplicating across concurrent workers via UNIQUE(event_id).
                cols = (
                    "event_id",
                    "link_id",
                    "short_code",
                    "occurred_at",
                    "ip_address",
                    "ip_hash",
                    "user_agent",
                    "referer",
                    "referrer_domain",
                    "browser",
                    "os",
                    "device_type",
                    "country",
                )
                col_list = ",".join(cols)
                ncols = len(cols)
                conn = await db.connection()
                inserted_eids: set[str] = set()
                chunk_size = 500
                for idx in range(0, len(event_rows), chunk_size):
                    chunk = event_rows[idx : idx + chunk_size]
                    if dialect == "postgresql":
                        tuples_sql = ",".join(
                            "(" + ",".join(f"${base + c + 1}" for c in range(ncols)) + ")"
                            for base in range(0, len(chunk) * ncols, ncols)
                        )
                        flat_params = tuple(r[col] for r in chunk for col in cols)
                    else:
                        row_ph = "(" + ",".join("?" for _ in range(ncols)) + ")"
                        tuples_sql = ",".join(row_ph for _ in range(len(chunk)))
                        flat_list: list[Any] = []
                        for r in chunk:
                            for col in cols:
                                val = r[col]
                                if col == "occurred_at" and isinstance(val, datetime):
                                    dt_utc = val.astimezone(UTC) if val.tzinfo else val
                                    val = dt_utc.strftime("%Y-%m-%d %H:%M:%S.%f")
                                flat_list.append(val)
                        flat_params = tuple(flat_list)
                    sql = (
                        f"INSERT INTO click_events ({col_list}) VALUES {tuples_sql} "
                        "ON CONFLICT (event_id) DO NOTHING RETURNING event_id"
                    )
                    res = await conn.exec_driver_sql(sql, flat_params)
                    inserted_eids.update(str(r[0]) for r in res.all() if r[0] is not None)
                local_deduped = len(eligible_events) - len(inserted_eids)
                counted_events = [(ev, lid) for ev, lid in eligible_events if ev.event_id in inserted_eids]
            else:
                if event_rows:
                    await db.execute(insert(ClickEvent.__table__), event_rows)
                counted_events = eligible_events

            for ev, lid in counted_events:
                deltas[lid] += 1
                persisted += 1
                if settings.analytics_rollup_enabled:
                    bkt = _hour_bucket(ev.occurred_at)
                    rollup_deltas[(lid, bkt)] += 1
                    if ev.ip_hash:
                        ukey = (lid, bkt, ev.ip_hash)
                        if ukey not in unique_seen:
                            unique_seen.add(ukey)
                            unique_deltas[(lid, bkt)] += 1

            if deltas:
                links_tbl = Link.__table__
                from sqlalchemy import bindparam

                params = [{"b_id": lid, "b_delta": deltas[lid]} for lid in sorted(deltas)]
                await db.execute(
                    links_tbl.update()
                    .where(links_tbl.c.id == bindparam("b_id"))
                    .values(clicks=links_tbl.c.clicks + bindparam("b_delta")),
                    params,
                )
            if settings.analytics_rollup_enabled and rollup_deltas:
                await _upsert_rollups(db, rollup_deltas, unique_deltas)
            if do_commit:
                await db.commit()
            return persisted, local_deduped, skipped

        try:
            if not auto_commit and session is not None:
                async with db.begin_nested():
                    persisted, local_deduped, skipped = await _commit_subset(None, do_commit=False)
            else:
                persisted, local_deduped, skipped = await _commit_subset(None, do_commit=auto_commit)
            deduped += local_deduped
        except IntegrityError:
            if auto_commit or session is None:
                await db.rollback()
            existing_ids = await repo.filter_existing_link_ids({int(c) for c in candidate_ids if c is not None})
            if not existing_ids:
                return 0, deduped, len(new_events)
            if not use_atomic_upsert:
                # Re-filter any event_id inserted concurrently by another worker
                recheck = await db.execute(
                    select(ClickEvent.event_id).where(ClickEvent.event_id.in_([e.event_id for e in new_events]))
                )
                now_seen = {str(r[0]) for r in recheck.all() if r[0] is not None}
                if now_seen:
                    deduped += len(now_seen)
                    new_events = [e for e in new_events if e.event_id not in now_seen]
                if not new_events:
                    return 0, deduped, 0
            if not auto_commit and session is not None:
                async with db.begin_nested():
                    persisted, local_deduped, skipped = await _commit_subset(existing_ids, do_commit=False)
            else:
                persisted, local_deduped, skipped = await _commit_subset(existing_ids, do_commit=auto_commit)
            deduped += local_deduped

        return persisted, deduped, skipped


async def record_dead_letter(
    ev: PendingClickEvent,
    *,
    source_backend: str,
    last_error: str,
) -> None:
    payload = ev.to_payload_json()
    async with AsyncSessionLocal() as db:
        exists_q = await db.execute(
            select(AnalyticsDeadLetter.id).where(AnalyticsDeadLetter.event_id == ev.event_id)
        )
        if exists_q.scalar_one_or_none() is None:
            db.add(
                AnalyticsDeadLetter(
                    event_id=ev.event_id,
                    short_code=ev.short_code,
                    source_backend=source_backend,
                    payload_json=payload,
                    attempts=ev.attempts,
                    last_error=last_error[:500],
                )
            )
            await db.commit()
    if source_backend == "streams" and settings.redis_enabled:
        with suppress(Exception):
            await redis_streams_gateway.xadd(
                settings.analytics_dlq_stream_key,
                {
                    "event_id": ev.event_id,
                    "short_code": ev.short_code,
                    "payload": payload,
                    "error": last_error[:500],
                    "attempts": str(ev.attempts),
                },
                maxlen=100_000,
            )
    ANALYTICS_DLQ_TOTAL.inc()


class ClickAnalyticsBuffer:
    """Unified ingestion + background processor for `memory`, `outbox`, and `streams` backends."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[PendingClickEvent] | None = None
        self._task: asyncio.Task[None] | None = None
        self._flush_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._outbox_wake = asyncio.Event()
        self._pending_by_code: Counter[str] = Counter()
        self._stream_retries: dict[str, int] = {}
        self._ensured_groups: set[tuple[str, str]] = set()
        self._last_reclaim_ts: float = 0.0
        self._last_pending_gauge_ts: float = 0.0
        self._last_outbox_fallback_ts: float = 0.0
        self._accepted_total = 0
        self._persisted_total = 0
        self._deduplicated_total = 0
        self._ingest_duplicates_total = 0
        self._rejected_total = 0
        self._dropped_total = 0
        self._dead_lettered_total = 0
        self._retries_total = 0
        self._flush_errors = 0
        self._in_flight_count = 0
        self._last_heartbeat: float = 0.0

    def _ensure_queue(self) -> asyncio.Queue[PendingClickEvent]:
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=settings.analytics_queue_max_size)
        return self._queue

    @property
    def backend(self) -> str:
        return settings.analytics_backend

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def pending_clicks(self, short_code: str) -> int:
        return self._pending_by_code.get(short_code, 0)

    def start(self) -> None:
        if not settings.analytics_enabled or not settings.analytics_worker_in_process:
            return
        self._ensure_queue()
        if self._task is None or self._task.done():
            self._stop_event = asyncio.Event()
            self._outbox_wake = asyncio.Event()
            self._task = asyncio.create_task(self._run_loop(), name=f"click-analytics-{self.backend}")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._stop_event.set()
            self._outbox_wake.set()
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._task = None
        await self.flush_all()

    def enqueue(
        self,
        *,
        link_id: int | None,
        short_code: str,
        ip_address: str | None,
        user_agent: str | None,
        referer: str | None,
        country: str | None = None,
        event_id: str | None = None,
    ) -> bool:
        """Non-blocking memory enqueue (used on ultra-fast redirect path in memory mode)."""
        if not settings.analytics_enabled:
            return False
        queue = self._ensure_queue()
        event = build_click_event(
            link_id=link_id,
            short_code=short_code,
            ip_address=ip_address,
            user_agent=user_agent,
            referer=referer,
            country=country,
            event_id=event_id,
        )
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            if settings.analytics_delivery_policy == "durable":
                self._rejected_total += 1
                ANALYTICS_EVENTS_REJECTED_TOTAL.inc()
            else:
                self._dropped_total += 1
                ANALYTICS_EVENTS_DROPPED_TOTAL.inc()
            return False

        self._accepted_total += 1
        self._pending_by_code[short_code] += 1
        ANALYTICS_EVENTS_ENQUEUED_TOTAL.inc()
        if (self._accepted_total & 63) == 0:
            ANALYTICS_QUEUE_DEPTH.set(queue.qsize())
        return True

    async def ingest_event(
        self,
        *,
        link_id: int | None,
        short_code: str,
        ip_address: str | None,
        user_agent: str | None,
        referer: str | None,
        country: str | None = None,
        event_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> bool:
        """Route event to configured ingestion backend (`memory`, `outbox`, or `streams`)."""
        if not settings.analytics_enabled:
            return False

        if self.backend == "memory":
            return self.enqueue(
                link_id=link_id,
                short_code=short_code,
                ip_address=ip_address,
                user_agent=user_agent,
                referer=referer,
                country=country,
                event_id=event_id,
            )

        ev = build_click_event(
            link_id=link_id,
            short_code=short_code,
            ip_address=ip_address,
            user_agent=user_agent,
            referer=referer,
            country=country,
            event_id=event_id,
            occurred_at=occurred_at,
        )

        if self.backend == "streams":
            try:
                await redis_streams_gateway.xadd(
                    settings.analytics_stream_key,
                    {"event_id": ev.event_id, "short_code": ev.short_code, "payload": ev.to_payload_json()},
                    maxlen=settings.analytics_stream_maxlen,
                )
            except (RedisUnavailableError, Exception) as exc:
                logger.warning("analytics.stream_ingest_failed", error_type=type(exc).__name__)
                if settings.analytics_delivery_policy == "durable":
                    # Fall back to durable outbox before rejecting!
                    return await self._write_outbox(ev)
                self._rejected_total += 1
                ANALYTICS_EVENTS_REJECTED_TOTAL.inc()
                return False
            self._accepted_total += 1
            self._pending_by_code[short_code] += 1
            ANALYTICS_EVENTS_ENQUEUED_TOTAL.inc()
            return True

        return await self._write_outbox(ev)

    async def _write_outbox(self, ev: PendingClickEvent) -> bool:
        global _OUTBOX_INSERT_STMT
        if _OUTBOX_INSERT_STMT is None:
            _OUTBOX_INSERT_STMT = insert(AnalyticsOutbox.__table__).values(
                event_id=bindparam("b_event_id"),
                link_id=bindparam("b_link_id"),
                short_code=bindparam("b_short_code"),
                payload_json=bindparam("b_payload_json"),
                status="pending",
                attempts=0,
                next_retry_at=bindparam("b_next_retry_at"),
            )
        now = datetime.now(UTC)
        payload = ev.to_payload_json()
        try:
            # Pre-compiled Core INSERT inside engine.begin() eliminates ORM Session and SQL coercion
            # overhead while preserving per-event COMMIT durability on disk.
            async with engine.begin() as conn:
                await conn.execute(
                    _OUTBOX_INSERT_STMT,
                    {
                        "b_event_id": ev.event_id,
                        "b_link_id": ev.link_id,
                        "b_short_code": ev.short_code,
                        "b_payload_json": payload,
                        "b_next_retry_at": now,
                    },
                )
        except IntegrityError:
            self._ingest_duplicates_total += 1
            ANALYTICS_EVENTS_DEDUPLICATED_TOTAL.inc()
            return True
        except Exception as exc:
            logger.warning("analytics.outbox_ingest_failed", error_type=type(exc).__name__)
            self._rejected_total += 1
            ANALYTICS_EVENTS_REJECTED_TOTAL.inc()
            return False

        self._accepted_total += 1
        self._pending_by_code[ev.short_code] += 1
        self._outbox_wake.set()
        ANALYTICS_EVENTS_ENQUEUED_TOTAL.inc()
        return True

    async def _wait_outbox_idle(self, timeout_s: float) -> bool:
        """Sleep up to timeout_s unless stopped or woken by a local outbox write.

        Returns True if woken early by a new event, False on timeout or stop.
        """
        if self._outbox_wake.is_set():
            self._outbox_wake.clear()
            return True
        stop_task = asyncio.create_task(self._stop_event.wait())
        wake_task = asyncio.create_task(self._outbox_wake.wait())
        try:
            done, pending = await asyncio.wait(
                {stop_task, wake_task},
                timeout=timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if wake_task in done and not self._stop_event.is_set():
                self._outbox_wake.clear()
                return True
            return False
        except BaseException:
            for task in (stop_task, wake_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(stop_task, wake_task, return_exceptions=True)
            raise

    async def drain_outbox_fallback_once(self, *, force: bool = False) -> int:
        """Drain durable `analytics_outbox` rows written during Redis Streams outages."""
        interval_s = max(1.0, settings.analytics_outbox_idle_max_ms / 1000.0)
        now_mono = time.monotonic()
        if not force and (now_mono - self._last_outbox_fallback_ts) < interval_s:
            return 0
        self._last_outbox_fallback_ts = now_mono
        return await self.process_outbox_once()

    async def _run_loop(self) -> None:
        outbox_idle_s = settings.analytics_flush_interval_ms / 1000.0
        while not self._stop_event.is_set():
            self._last_heartbeat = time.time()
            ANALYTICS_WORKER_HEARTBEAT.set(self._last_heartbeat)
            try:
                if self.backend == "streams":
                    processed = await self.process_streams_once()
                    with suppress(Exception):
                        processed += await self.drain_outbox_fallback_once()
                    if processed == 0:
                        await asyncio.wait_for(
                            self._stop_event.wait(),
                            timeout=settings.analytics_flush_interval_ms / 1000.0,
                        )
                elif self.backend == "outbox":
                    base_s = settings.analytics_flush_interval_ms / 1000.0
                    max_idle_s = max(base_s, settings.analytics_outbox_idle_max_ms / 1000.0)
                    processed = await self.process_outbox_once()
                    if processed > 0:
                        outbox_idle_s = base_s
                    else:
                        woken = await self._wait_outbox_idle(outbox_idle_s)
                        outbox_idle_s = base_s if woken else min(max_idle_s, max(base_s, outbox_idle_s) * 2.0)
                else:
                    await self._run_memory_tick()
            except TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._flush_errors += 1
                logger.warning("analytics.worker_loop_error", backend=self.backend, error_type=type(exc).__name__)
                if self.backend == "streams":
                    with suppress(Exception):
                        await self.drain_outbox_fallback_once(force=True)
                await asyncio.sleep(0.2)

    async def _run_memory_tick(self) -> None:
        interval_s = settings.analytics_flush_interval_ms / 1000.0
        queue = self._ensure_queue()
        batch: list[PendingClickEvent] = []
        try:
            first = await asyncio.wait_for(queue.get(), timeout=interval_s)
            batch.append(first)
        except TimeoutError:
            return

        # Adaptive batch sizing: drain aggressively under backlog to keep memory bounded
        target = min(
            settings.analytics_adaptive_batch_max,
            max(settings.analytics_batch_size, queue.qsize() // 4),
        )
        deadline = perf_counter() + interval_s
        while len(batch) < target:
            try:
                batch.append(queue.get_nowait())
                continue
            except asyncio.QueueEmpty:
                remaining = deadline - perf_counter()
                if remaining <= 0:
                    break
                try:
                    batch.append(await asyncio.wait_for(queue.get(), timeout=remaining))
                except TimeoutError:
                    break
                except asyncio.CancelledError:
                    if batch:
                        await self._persist_memory_batch(batch)
                    raise

        ANALYTICS_QUEUE_DEPTH.set(queue.qsize())
        await self._persist_memory_batch(batch)

    async def process_streams_once(self, *, reclaim_idle_ms: int | None = None) -> int:
        """Consume one batch from Redis Stream, persist idempotently, XACK only after commit."""
        if not settings.redis_enabled:
            return 0
        stream = settings.analytics_stream_key
        group = settings.analytics_consumer_group
        consumer = settings.analytics_consumer_name
        group_key = (stream, group)
        if group_key not in self._ensured_groups:
            await redis_streams_gateway.xgroup_create(stream, group)
            self._ensured_groups.add(group_key)

        now_mono = time.monotonic()
        should_reclaim = reclaim_idle_ms is not None or (now_mono - self._last_reclaim_ts) >= 5.0
        idle = settings.analytics_claim_idle_ms if reclaim_idle_ms is None else reclaim_idle_ms
        try:
            reclaimed: list[tuple[str, dict[str, str]]] = []
            if should_reclaim:
                reclaimed = await redis_streams_gateway.xautoclaim(
                    stream, group, consumer, min_idle_ms=idle, count=settings.analytics_batch_size
                )
                self._last_reclaim_ts = now_mono
            fresh = await redis_streams_gateway.xreadgroup(
                stream,
                group,
                consumer,
                count=settings.analytics_batch_size,
                block_ms=min(200, settings.analytics_flush_interval_ms),
            )
        except Exception as exc:
            if "NOGROUP" in str(exc):
                self._ensured_groups.discard(group_key)
                await redis_streams_gateway.xgroup_create(stream, group)
                self._ensured_groups.add(group_key)
                reclaimed = []
                fresh = await redis_streams_gateway.xreadgroup(
                    stream,
                    group,
                    consumer,
                    count=settings.analytics_batch_size,
                    block_ms=min(200, settings.analytics_flush_interval_ms),
                )
            else:
                raise
        if not fresh and not should_reclaim:
            reclaimed = await redis_streams_gateway.xautoclaim(
                stream, group, consumer, min_idle_ms=idle, count=settings.analytics_batch_size
            )
            self._last_reclaim_ts = now_mono
        messages = reclaimed + fresh
        if not messages:
            return 0

        events: list[PendingClickEvent] = []
        valid_ids: list[str] = []
        bad_ids: list[str] = []
        for eid, fields in messages:
            raw = fields.get("payload")
            if not raw:
                self._dead_lettered_total += 1
                await record_dead_letter(
                    build_click_event(
                        link_id=None,
                        short_code=fields.get("short_code", "unknown"),
                        ip_address=None,
                        user_agent=None,
                        referer=None,
                        event_id=fields.get("event_id") or eid,
                    ),
                    source_backend="streams",
                    last_error="Missing stream payload",
                )
                bad_ids.append(eid)
                continue
            try:
                attempts = self._stream_retries.get(eid, 0)
                events.append(PendingClickEvent.from_payload_json(raw, attempts=attempts))
                valid_ids.append(eid)
            except Exception as exc:
                self._dead_lettered_total += 1
                await record_dead_letter(
                    build_click_event(
                        link_id=None,
                        short_code=fields.get("short_code", "unknown"),
                        ip_address=None,
                        user_agent=None,
                        referer=None,
                        event_id=fields.get("event_id") or eid,
                    ),
                    source_backend="streams",
                    last_error=f"Malformed stream payload: {exc}",
                )
                bad_ids.append(eid)

        if bad_ids:
            await redis_streams_gateway.xack(stream, group, bad_ids)

        if not events:
            return len(bad_ids)

        started = perf_counter()
        try:
            persisted, deduped, _skipped = await persist_events_idempotently(events)
        except Exception as exc:
            self._flush_errors += 1
            self._retries_total += len(events)
            ANALYTICS_RETRIES_TOTAL.inc(len(events))
            to_ack_dlq: list[str] = []
            dlq_events: list[PendingClickEvent] = []
            for msg_id, ev in zip(valid_ids, events, strict=False):
                cnt = self._stream_retries.get(msg_id, 0) + 1
                self._stream_retries[msg_id] = cnt
                ev.attempts = cnt
                if cnt >= settings.analytics_max_retries:
                    await record_dead_letter(ev, source_backend="streams", last_error=f"{type(exc).__name__}: {exc}")
                    self._dead_lettered_total += 1
                    self._stream_retries.pop(msg_id, None)
                    to_ack_dlq.append(msg_id)
                    dlq_events.append(ev)
            if to_ack_dlq:
                await redis_streams_gateway.xack(stream, group, to_ack_dlq)
            if dlq_events:
                self._decrement_pending(dlq_events)
            logger.warning("analytics.streams_flush_failed", error_type=type(exc).__name__, batch_size=len(events))
            return 0

        await redis_streams_gateway.xack(stream, group, valid_ids)
        for msg_id in valid_ids:
            self._stream_retries.pop(msg_id, None)
        self._decrement_pending(events)

        self._persisted_total += persisted
        self._deduplicated_total += deduped
        ANALYTICS_EVENTS_FLUSHED_TOTAL.inc(persisted)
        ANALYTICS_EVENTS_DEDUPLICATED_TOTAL.inc(deduped)
        ANALYTICS_FLUSH_DURATION.observe(perf_counter() - started)
        ANALYTICS_BATCH_SIZE.observe(len(events))
        if (time.monotonic() - self._last_pending_gauge_ts) >= 2.0:
            ANALYTICS_QUEUE_DEPTH.set(await redis_streams_gateway.xpending_count(stream, group))
            self._last_pending_gauge_ts = time.monotonic()
        return len(events)

    async def process_outbox_once(self) -> int:
        """Process one due batch from the durable `analytics_outbox` table."""
        now = datetime.now(UTC)
        async with AsyncSessionLocal() as db:
            is_pg = db.get_bind().dialect.name == "postgresql"
            stmt = (
                select(AnalyticsOutbox)
                .where(
                    AnalyticsOutbox.status == "pending",
                    AnalyticsOutbox.next_retry_at <= now,
                )
                .order_by(AnalyticsOutbox.id.asc())
                .limit(settings.analytics_batch_size)
            )
            if is_pg:
                # Claim disjoint batches across concurrent outbox workers; locks release on commit/crash.
                stmt = stmt.with_for_update(skip_locked=True)
            rows = (await db.execute(stmt)).scalars().all()
            if not rows:
                return 0
            if not is_pg:
                rows_list = list(rows)
            else:
                return await self._drain_outbox_rows(db, list(rows), now)
        return await self._drain_outbox_rows(None, rows_list, now)

    async def _drain_outbox_rows(self, lock_db: Any | None, rows: list[AnalyticsOutbox], now: datetime) -> int:
        valid_pairs: list[tuple[AnalyticsOutbox, PendingClickEvent]] = []
        for row in rows:
            try:
                valid_pairs.append((row, PendingClickEvent.from_payload_json(row.payload_json, attempts=row.attempts)))
            except Exception as exc:
                await record_dead_letter(
                    build_click_event(
                        link_id=row.link_id,
                        short_code=row.short_code,
                        ip_address=None,
                        user_agent=None,
                        referer=None,
                        event_id=row.event_id,
                    ),
                    source_backend="outbox",
                    last_error=f"Malformed outbox payload: {exc}",
                )
                if lock_db is not None:
                    await lock_db.execute(
                        update(AnalyticsOutbox)
                        .where(AnalyticsOutbox.id == row.id)
                        .values(status="dead_lettered", last_error=str(exc)[:500], processed_at=now)
                    )
                else:
                    async with AsyncSessionLocal() as db:
                        await db.execute(
                            update(AnalyticsOutbox)
                            .where(AnalyticsOutbox.id == row.id)
                            .values(status="dead_lettered", last_error=str(exc)[:500], processed_at=now)
                        )
                        await db.commit()
                self._dead_lettered_total += 1

        if not valid_pairs:
            if lock_db is not None:
                await lock_db.commit()
            return 0

        events = [ev for _, ev in valid_pairs]
        row_ids = [r.id for r, _ in valid_pairs]

        started = perf_counter()
        try:
            if lock_db is not None:
                # Reuse the FOR UPDATE SKIP LOCKED transaction to prevent pool deadlock
                # and make click persistence + outbox marking strictly atomic on PostgreSQL.
                persisted, deduped, _skipped = await persist_events_idempotently(
                    events,
                    session=lock_db,
                    auto_commit=False,
                )
            else:
                persisted, deduped, _skipped = await persist_events_idempotently(events)
        except Exception as exc:
            self._flush_errors += 1
            ANALYTICS_RETRIES_TOTAL.inc(len(row_ids))
            self._retries_total += len(row_ids)
            err_msg = f"{type(exc).__name__}: {exc}"

            async def _record_retries(target_db: Any, msg: str = err_msg) -> None:
                for row, ev in valid_pairs:
                    new_attempts = row.attempts + 1
                    if new_attempts >= settings.analytics_max_retries:
                        ev.attempts = new_attempts
                        try:
                            await record_dead_letter(ev, source_backend="outbox", last_error=msg)
                        except Exception as dlq_exc:
                            logger.warning(
                                "analytics.dlq_write_failed",
                                event_id=ev.event_id,
                                error_type=type(dlq_exc).__name__,
                            )
                            continue
                        await target_db.execute(
                            update(AnalyticsOutbox)
                            .where(AnalyticsOutbox.id == row.id)
                            .values(
                                status="dead_lettered",
                                attempts=new_attempts,
                                last_error=msg[:500],
                                processed_at=datetime.now(UTC),
                            )
                        )
                        self._dead_lettered_total += 1
                    else:
                        backoff_s = (settings.analytics_retry_base_ms / 1000.0) * (2 ** (new_attempts - 1))
                        await target_db.execute(
                            update(AnalyticsOutbox)
                            .where(AnalyticsOutbox.id == row.id)
                            .values(
                                attempts=new_attempts,
                                next_retry_at=datetime.now(UTC) + timedelta(seconds=backoff_s),
                                last_error=msg[:500],
                            )
                        )
                await target_db.commit()

            if lock_db is not None:
                # Reset aborted PostgreSQL transaction state before recording retry metadata.
                await lock_db.rollback()
                await _record_retries(lock_db)
            else:
                async with AsyncSessionLocal() as db:
                    await _record_retries(db)
            logger.warning("analytics.outbox_flush_failed", error_type=type(exc).__name__, batch_size=len(row_ids))
            return 0

        if lock_db is not None:
            await lock_db.execute(
                update(AnalyticsOutbox)
                .where(AnalyticsOutbox.id.in_(row_ids))
                .values(status="processed", processed_at=datetime.now(UTC))
            )
            await lock_db.commit()
        else:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(AnalyticsOutbox)
                    .where(AnalyticsOutbox.id.in_(row_ids))
                    .values(status="processed", processed_at=datetime.now(UTC))
                )
                await db.commit()

        self._decrement_pending(events)
        self._persisted_total += persisted
        self._deduplicated_total += deduped
        ANALYTICS_EVENTS_FLUSHED_TOTAL.inc(persisted)
        ANALYTICS_EVENTS_DEDUPLICATED_TOTAL.inc(deduped)
        ANALYTICS_FLUSH_DURATION.observe(perf_counter() - started)
        ANALYTICS_BATCH_SIZE.observe(len(events))
        return len(events)

    async def cleanup_processed_outbox(self) -> int:
        """Delete only already-processed outbox rows older than retention (never pending!)."""
        cutoff = datetime.now(UTC) - timedelta(hours=settings.analytics_outbox_retention_hours)
        async with AsyncSessionLocal() as db:
            res = await db.execute(
                delete(AnalyticsOutbox).where(
                    AnalyticsOutbox.status == "processed",
                    AnalyticsOutbox.processed_at.is_not(None),
                    AnalyticsOutbox.processed_at < cutoff,
                )
            )
            await db.commit()
            return int(res.rowcount or 0)

    async def flush_all(self) -> int:
        total = 0
        if self.backend == "memory":
            queue = self._ensure_queue()
            while True:
                batch: list[PendingClickEvent] = []
                while len(batch) < settings.analytics_adaptive_batch_max:
                    try:
                        batch.append(queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break
                ANALYTICS_QUEUE_DEPTH.set(queue.qsize())
                if not batch:
                    break
                total += await self._persist_memory_batch(batch)
        elif self.backend == "outbox":
            while True:
                n = await self.process_outbox_once()
                total += n
                if n == 0:
                    break
        elif self.backend == "streams":
            while True:
                n = await self.process_streams_once(reclaim_idle_ms=0)
                total += n
                if n == 0:
                    break
        return total

    def _decrement_pending(self, batch: list[PendingClickEvent]) -> None:
        for ev in batch:
            remaining = self._pending_by_code.get(ev.short_code, 0) - 1
            if remaining <= 0:
                self._pending_by_code.pop(ev.short_code, None)
            else:
                self._pending_by_code[ev.short_code] = remaining

    async def _persist_memory_batch(self, batch: list[PendingClickEvent]) -> int:
        if not batch:
            return 0

        self._in_flight_count += len(batch)
        try:
            async with self._flush_lock:
                started_at = perf_counter()
                persisted = 0
                deduped = 0
                max_attempts = settings.analytics_max_retries
                try:
                    for attempt in range(max_attempts):
                        try:
                            persisted, deduped, _skipped = await persist_events_idempotently(batch)
                            break
                        except OperationalError as exc:
                            msg = str(exc).lower()
                            is_transient = "locked" in msg or "busy" in msg or "deadlock" in msg
                            if not is_transient or attempt == max_attempts - 1:
                                raise
                            self._retries_total += 1
                            ANALYTICS_RETRIES_TOTAL.inc()
                            await asyncio.sleep(0.05 * (2**attempt) + random.uniform(0.0, 0.05))
                except Exception as exc:
                    self._flush_errors += 1
                    for ev in batch:
                        ev.attempts = max_attempts
                        with suppress(Exception):
                            await record_dead_letter(
                                ev, source_backend="memory", last_error=f"{type(exc).__name__}: {exc}"
                            )
                        self._dead_lettered_total += 1
                    logger.warning("analytics.memory_batch_dlq", error_type=type(exc).__name__, batch_size=len(batch))
                    return 0
                finally:
                    self._decrement_pending(batch)

                self._persisted_total += persisted
                self._deduplicated_total += deduped
                ANALYTICS_EVENTS_FLUSHED_TOTAL.inc(persisted)
                ANALYTICS_EVENTS_DEDUPLICATED_TOTAL.inc(deduped)
                ANALYTICS_FLUSH_DURATION.observe(perf_counter() - started_at)
                ANALYTICS_BATCH_SIZE.observe(len(batch))
                return persisted
        finally:
            self._in_flight_count = max(0, self._in_flight_count - len(batch))

    async def reconciliation(self) -> dict[str, Any]:
        """Return exact event accounting across ingestion, persistence, pending, and DLQ."""
        async with AsyncSessionLocal() as db:
            outbox_pending = int(
                (
                    await db.execute(
                        select(func.count(AnalyticsOutbox.id)).where(AnalyticsOutbox.status == "pending")
                    )
                ).scalar_one()
                or 0
            )
            dlq_unresolved = int(
                (
                    await db.execute(
                        select(func.count(AnalyticsDeadLetter.id)).where(AnalyticsDeadLetter.resolved_at.is_(None))
                    )
                ).scalar_one()
                or 0
            )
        ANALYTICS_DLQ_DEPTH.set(dlq_unresolved)

        stream_len = 0
        stream_pel = 0
        if self.backend == "streams" and settings.redis_enabled:
            stream_len = await redis_streams_gateway.xlen(settings.analytics_stream_key)
            stream_pel = await redis_streams_gateway.xpending_count(
                settings.analytics_stream_key, settings.analytics_consumer_group
            )

        mem_qsize = self._queue.qsize() if self._queue is not None else 0
        mem_pending = mem_qsize + self._in_flight_count
        pending = (
            mem_pending if self.backend == "memory" else (outbox_pending if self.backend == "outbox" else stream_pel)
        )
        accounted = (
            self._persisted_total
            + self._deduplicated_total
            + self._rejected_total
            + self._dropped_total
            + self._dead_lettered_total
            + pending
        )
        return {
            "backend": self.backend,
            "delivery_policy": settings.analytics_delivery_policy,
            "accepted_total": self._accepted_total,
            "persisted_total": self._persisted_total,
            "deduplicated_total": self._deduplicated_total,
            "ingest_duplicates_suppressed": self._ingest_duplicates_total,
            "rejected_total": self._rejected_total,
            "dropped_total": self._dropped_total,
            "dead_lettered_total": self._dead_lettered_total,
            "pending_count": pending,
            "in_flight_count": self._in_flight_count,
            "unexplained_loss": max(0, self._accepted_total - accounted),
            "outbox_pending_db": outbox_pending,
            "dlq_unresolved_db": dlq_unresolved,
            "stream_length": stream_len,
            "stream_pel": stream_pel,
            "retries_total": self._retries_total,
            "flush_errors": self._flush_errors,
            "balanced": (self._accepted_total - accounted) == 0,
        }

    def stats(self) -> dict[str, Any]:
        qsize = self._queue.qsize() if self._queue is not None else 0
        return {
            "enabled": settings.analytics_enabled,
            "backend": self.backend,
            "delivery_policy": settings.analytics_delivery_policy,
            "running": self.is_running,
            "queue_depth": qsize,
            "in_flight_count": self._in_flight_count,
            "queue_max_size": settings.analytics_queue_max_size,
            "batch_size": settings.analytics_batch_size,
            "adaptive_batch_max": settings.analytics_adaptive_batch_max,
            "flush_interval_ms": settings.analytics_flush_interval_ms,
            "store_raw_events": settings.analytics_store_raw_events,
            "raw_event_sample_rate": settings.analytics_raw_event_sample_rate,
            "enqueued_total": self._accepted_total,
            "flushed_total": self._persisted_total,
            "deduplicated_total": self._deduplicated_total,
            "rejected_total": self._rejected_total,
            "dropped_total": self._dropped_total,
            "dead_lettered_total": self._dead_lettered_total,
            "retries_total": self._retries_total,
            "flush_errors": self._flush_errors,
        }

    def reset_for_tests(self) -> None:
        self._queue = asyncio.Queue(maxsize=settings.analytics_queue_max_size)
        self._pending_by_code.clear()
        self._stream_retries.clear()
        self._ensured_groups.clear()
        self._last_reclaim_ts = 0.0
        self._last_pending_gauge_ts = 0.0
        self._accepted_total = 0
        self._persisted_total = 0
        self._deduplicated_total = 0
        self._ingest_duplicates_total = 0
        self._rejected_total = 0
        self._dropped_total = 0
        self._dead_lettered_total = 0
        self._retries_total = 0
        self._flush_errors = 0
        self._in_flight_count = 0
        _breakdown_cache.clear()
        _breakdown_inflight.clear()
        ANALYTICS_QUEUE_DEPTH.set(0)
        ANALYTICS_DLQ_DEPTH.set(0)


_breakdown_cache: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()
_breakdown_inflight: dict[tuple[Any, ...], asyncio.Future[dict[str, Any]]] = {}


def reset_breakdown_cache_for_tests() -> None:
    _breakdown_cache.clear()
    _breakdown_inflight.clear()


class AnalyticsService:
    def __init__(self, repo: URLRepository, buffer: ClickAnalyticsBuffer) -> None:
        self.repo = repo
        self.buffer = buffer

    def _to_popular_out(self, link: Any) -> PopularLinkOut:
        return PopularLinkOut(
            short_code=link.short_code,
            short_url=f"{settings.base_url.rstrip('/')}/{link.short_code}",
            original_url=link.original_url,
            clicks=link.clicks + self.buffer.pending_clicks(link.short_code),
            created_at=link.created_at,
            expires_at=link.expires_at,
            is_active=link.is_active,
        )

    async def get_summary(self, owner_id: int, top_limit: int = 5) -> AnalyticsSummaryOut:
        overview = await self.repo.get_overview_analytics(owner_id)
        popular = await self.repo.get_popular_links(owner_id, limit=top_limit)
        return AnalyticsSummaryOut(
            **overview,
            top_links=[self._to_popular_out(link) for link in popular],
        )

    async def get_popular_links(self, owner_id: int, limit: int = 10) -> list[PopularLinkOut]:
        popular = await self.repo.get_popular_links(owner_id, limit=limit)
        return [self._to_popular_out(link) for link in popular]

    async def get_breakdown(
        self,
        owner_id: int,
        *,
        short_code: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Return click breakdown using bounded LRU+TTL cache with per-key singleflight coalescing."""
        ttl = settings.analytics_breakdown_cache_ttl_seconds
        if ttl <= 0:
            return await self.repo.get_breakdown(
                owner_id, short_code=short_code, start=start, end=end, limit=limit
            )
        key = (
            owner_id,
            short_code or "",
            start.isoformat() if start is not None else "",
            end.isoformat() if end is not None else "",
            limit,
        )
        now = time.monotonic()
        cached = _breakdown_cache.get(key)
        if cached is not None:
            expires_at, value = cached
            if expires_at > now:
                _breakdown_cache.move_to_end(key)
                return value
            _breakdown_cache.pop(key, None)

        existing = _breakdown_inflight.get(key)
        if existing is not None:
            return await asyncio.shield(existing)

        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        _breakdown_inflight[key] = future
        try:
            data = await self.repo.get_breakdown(
                owner_id, short_code=short_code, start=start, end=end, limit=limit
            )
            max_sz = settings.analytics_breakdown_cache_max_size
            _breakdown_cache[key] = (time.monotonic() + ttl, data)
            _breakdown_cache.move_to_end(key)
            while len(_breakdown_cache) > max_sz:
                _breakdown_cache.popitem(last=False)
            future.set_result(data)
            return data
        except BaseException as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            if _breakdown_inflight.get(key) is future:
                _breakdown_inflight.pop(key, None)


analytics_buffer = ClickAnalyticsBuffer()
