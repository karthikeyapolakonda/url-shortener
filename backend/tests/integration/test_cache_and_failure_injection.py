"""Deterministic P0 tests for singleflight stampede, stale-cache resurrection fencing,
analytics crash recovery (outbox + emulated Redis Streams), and token rotation races."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import func, select

from app.cache import (
    CachedLink,
    cache_link_entry,
    evict_local_l1,
    get_cached_link,
    invalidate_link_cache,
    link_cache_key,
    redis_cache_gateway,
    redis_streams_gateway,
    resolve_link_singleflight,
)
from app.cache.link_cache import get_singleflight_stats, link_fence_key
from app.core.config import settings
from app.db import AsyncSessionLocal
from app.models import AnalyticsDeadLetter, AnalyticsOutbox, ClickEvent, Link
from app.services.analytics_service import (
    analytics_buffer,
    build_click_event,
    persist_events_idempotently,
)
from tests.conftest import register_and_auth


async def test_singleflight_500_concurrent_one_cold_key_and_distributions():
    settings.cache_enabled = True
    settings.l1_cache_enabled = True
    settings.redis_enabled = True
    before = get_singleflight_stats()

    # A. 500 synchronized requests against ONE cold key
    entered = asyncio.Event()
    release = asyncio.Event()
    db_calls = 0

    async def slow_loader() -> CachedLink:
        nonlocal db_calls
        db_calls += 1
        entered.set()
        await release.wait()
        return CachedLink(
            link_id=101,
            short_code="cold500",
            original_url="https://example.com/cold500",
            is_active=True,
            expires_at_ts=None,
        )

    tasks = [asyncio.create_task(resolve_link_singleflight("cold500", slow_loader)) for _ in range(500)]
    await entered.wait()
    # Allow all remaining 499 waiters to register on the singleflight future
    await asyncio.sleep(0.02)
    release.set()
    results = await asyncio.gather(*tasks)

    after_a = get_singleflight_stats()
    assert db_calls == 1
    assert after_a["leaders"] - before["leaders"] == 1
    assert after_a["coalesced_waiters"] - before["coalesced_waiters"] == 499
    assert after_a["active_inflight"] == 0
    assert len(results) == 500
    assert all(r is not None and r.original_url == "https://example.com/cold500" for r in results)

    # Verify both L1 and L2 are populated
    found, cached = await get_cached_link("cold500")
    assert found and cached is not None and cached.original_url == "https://example.com/cold500"
    assert await redis_cache_gateway.get(link_cache_key("cold500")) is not None

    # B. 500 concurrent requests across 500 DISTINCT cold keys
    distinct_calls = 0

    async def distinct_loader(i: int) -> CachedLink:
        nonlocal distinct_calls
        distinct_calls += 1
        await asyncio.sleep(0)
        return CachedLink(
            link_id=200 + i,
            short_code=f"dk{i}",
            original_url=f"https://example.com/dk/{i}",
            is_active=True,
            expires_at_ts=None,
        )

    distinct_res = await asyncio.gather(
        *(resolve_link_singleflight(f"dk{i}", lambda i=i: distinct_loader(i)) for i in range(500))
    )
    assert distinct_calls == 500
    assert all(r is not None for r in distinct_res)

    # C. 500 concurrent requests across 10 keys (50 per key -> at most 10 DB calls)
    mixed_calls = 0

    async def mixed_loader(i: int) -> CachedLink:
        nonlocal mixed_calls
        mixed_calls += 1
        await asyncio.sleep(0.01)
        return CachedLink(
            link_id=900 + i,
            short_code=f"mk{i}",
            original_url=f"https://example.com/mk/{i}",
            is_active=True,
            expires_at_ts=None,
        )

    mixed_res = await asyncio.gather(
        *(resolve_link_singleflight(f"mk{i % 10}", lambda k=i % 10: mixed_loader(k)) for i in range(500))
    )
    assert 1 <= mixed_calls <= 10
    assert all(r is not None for r in mixed_res)
    assert get_singleflight_stats()["active_inflight"] == 0


async def test_singleflight_db_failure_and_redis_outage_behavior():
    settings.cache_enabled = True
    settings.l1_cache_enabled = True
    settings.redis_enabled = True

    # D. DB lookup failure propagates cleanly to all 50 waiters and does NOT poison cache
    entered = asyncio.Event()
    release = asyncio.Event()

    async def failing_loader() -> CachedLink:
        entered.set()
        await release.wait()
        raise RuntimeError("db unavailable")

    tasks = [asyncio.create_task(resolve_link_singleflight("failkey", failing_loader)) for _ in range(50)]
    await entered.wait()
    await asyncio.sleep(0.01)
    release.set()
    outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    assert len(outcomes) == 50
    assert all(isinstance(o, RuntimeError) for o in outcomes)
    assert get_singleflight_stats()["active_inflight"] == 0
    found, _ = await get_cached_link("failkey")
    assert found is False

    # E. Redis unavailable during cache population still fills L1 and serves all waiters
    with patch.object(redis_cache_gateway, "set_if_unfenced", new=AsyncMock(side_effect=ConnectionError("redis down"))):
        entry = await resolve_link_singleflight(
            "redisdown",
            lambda: asyncio.sleep(
                0,
                result=CachedLink(1, "redisdown", "https://example.com/rd", True, None),
            ),
        )
    assert entry is not None and entry.original_url == "https://example.com/rd"
    found_l1, val_l1 = await get_cached_link("redisdown")
    assert found_l1 and val_l1 is not None and val_l1.original_url == "https://example.com/rd"


async def test_stale_cache_resurrection_fenced_on_delete_and_l2_fill(client: httpx.AsyncClient):
    settings.cache_enabled = True
    settings.l1_cache_enabled = True
    settings.redis_enabled = True

    # F/G. Concurrent deletion / invalidation while cold singleflight loader is in flight
    loader_started = asyncio.Event()
    allow_loader_finish = asyncio.Event()
    before_skips = get_singleflight_stats()["fenced_stale_skips"]

    async def stale_loader() -> CachedLink:
        loader_started.set()
        await allow_loader_finish.wait()
        return CachedLink(
            link_id=55,
            short_code="racecode",
            original_url="https://example.com/deleted-target",
            is_active=True,
            expires_at_ts=None,
        )

    read_task = asyncio.create_task(resolve_link_singleflight("racecode", stale_loader))
    await loader_started.wait()
    # Admin deletes/invalidates while DB lookup is still in flight
    await invalidate_link_cache("racecode")
    allow_loader_finish.set()
    await read_task

    assert get_singleflight_stats()["fenced_stale_skips"] == before_skips + 1
    found_after, val_after = await get_cached_link("racecode")
    assert found_after is False and val_after is None
    assert await redis_cache_gateway.get(link_cache_key("racecode")) is None
    assert await redis_cache_gateway.exists(link_fence_key("racecode")) is True

    # Cross-replica Redis fence prevents slow Worker A from writing stale entry into L2
    await cache_link_entry(
        CachedLink(55, "racecode", "https://example.com/stale-replica", True, None),
        skip_l1=True,
        if_unfenced=True,
    )
    assert await redis_cache_gateway.get(link_cache_key("racecode")) is None

    # L2 -> L1 fill invalidated mid-await must NOT resurrect L1 entry
    await cache_link_entry(
        CachedLink(56, "l2race", "https://example.com/old-l2", True, None),
        skip_l1=True,
    )
    evict_local_l1(["l2race"])
    orig_get = redis_cache_gateway.get

    async def slow_l2_get(key: str):
        val = await orig_get(key)
        if key == link_cache_key("l2race"):
            evict_local_l1(["l2race"])
        return val

    with patch.object(redis_cache_gateway, "get", new=slow_l2_get):
        await get_cached_link("l2race")
    # Ensure L1 itself did not retain the stale entry (remove L2 and check L1 miss)
    await redis_cache_gateway.delete(link_cache_key("l2race"))
    found_l1_only, _ = await get_cached_link("l2race")
    assert found_l1_only is False

    # update_link uses pure delete-on-write invalidation (does not warm stale entry after commit)
    hdrs = await register_and_auth(client, "upd-fence@example.com")
    cr = await client.post("/api/links", json={"url": "https://example.com/v1"}, headers=hdrs)
    code = cr.json()["short_code"]
    assert await redis_cache_gateway.get(link_cache_key(code)) is not None
    up = await client.patch(f"/api/links/{code}", json={"url": "https://example.com/v2"}, headers=hdrs)
    assert up.status_code == 200
    assert await redis_cache_gateway.get(link_cache_key(code)) is None
    redir = await client.get(f"/{code}")
    assert redir.status_code == 307 and redir.headers["location"] == "https://example.com/v2"


async def test_streams_missing_payload_dlq_and_partial_retry_accounting(client: httpx.AsyncClient):
    settings.analytics_backend = "streams"
    settings.analytics_max_retries = 2
    hdrs = await register_and_auth(client, "strm-dlq@example.com")
    code = (await client.post("/api/links", json={"url": "https://example.com/sd"}, headers=hdrs)).json()["short_code"]

    stream = settings.analytics_stream_key
    group = settings.analytics_consumer_group
    await redis_streams_gateway.xgroup_create(stream, group)
    # Message missing "payload" must be dead-lettered, never silently dropped
    await redis_streams_gateway.xadd(stream, {"event_id": "missing-pl-1", "short_code": code})
    processed_bad = await analytics_buffer.process_streams_once(reclaim_idle_ms=0)
    assert processed_bad == 1
    assert await redis_streams_gateway.xpending_count(stream, group) == 0
    async with AsyncSessionLocal() as db:
        dlq = (
            await db.execute(select(AnalyticsDeadLetter).where(AnalyticsDeadLetter.event_id == "missing-pl-1"))
        ).scalar_one_or_none()
    assert dlq is not None and dlq.last_error == "Missing stream payload"

    # Batch [A, B] where B is already on retry 1 and A is fresh: exhausting B must only decrement B
    ev_a = build_click_event(
        link_id=None, short_code="codeA", ip_address="1.1.1.1", user_agent="ua", referer=None, event_id="ev-a"
    )
    ev_b = build_click_event(
        link_id=None, short_code="codeB", ip_address="1.1.1.1", user_agent="ua", referer=None, event_id="ev-b"
    )
    id_a = await redis_streams_gateway.xadd(
        stream, {"event_id": ev_a.event_id, "short_code": "codeA", "payload": ev_a.to_payload_json()}
    )
    id_b = await redis_streams_gateway.xadd(
        stream, {"event_id": ev_b.event_id, "short_code": "codeB", "payload": ev_b.to_payload_json()}
    )
    analytics_buffer._pending_by_code["codeA"] = 1
    analytics_buffer._pending_by_code["codeB"] = 1
    analytics_buffer._stream_retries[id_b] = 1

    with patch(
        "app.services.analytics_service.persist_events_idempotently",
        new=AsyncMock(side_effect=RuntimeError("db down")),
    ):
        await analytics_buffer.process_streams_once(reclaim_idle_ms=0)

    assert analytics_buffer.pending_clicks("codeB") == 0
    assert analytics_buffer.pending_clicks("codeA") == 1
    assert analytics_buffer._stream_retries[id_a] == 1
    assert id_b not in analytics_buffer._stream_retries


async def test_streams_crash_after_db_commit_before_xack_is_idempotent(client: httpx.AsyncClient):
    settings.analytics_backend = "streams"
    hdrs = await register_and_auth(client, "ackcrash@example.com")
    code = (await client.post("/api/links", json={"url": "https://example.com/ac"}, headers=hdrs)).json()["short_code"]
    for _ in range(10):
        assert (await client.get(f"/{code}")).status_code == 307

    # Worker 1 commits DB inserts but crashes right before XACK
    with patch.object(redis_streams_gateway, "xack", new=AsyncMock(side_effect=RuntimeError("worker killed"))):
        with pytest.raises(RuntimeError, match="worker killed"):
            await analytics_buffer.process_streams_once(reclaim_idle_ms=0)

    # All 10 messages are still pending in PEL while already persisted in DB
    assert (
        await redis_streams_gateway.xpending_count(settings.analytics_stream_key, settings.analytics_consumer_group)
        == 10
    )

    # Worker 2 recovers via XAUTOCLAIM and replays exact same event_ids
    replayed = await analytics_buffer.process_streams_once(reclaim_idle_ms=0)
    assert replayed == 10
    assert (
        await redis_streams_gateway.xpending_count(settings.analytics_stream_key, settings.analytics_consumer_group)
        == 0
    )

    async with AsyncSessionLocal() as db:
        clicks = (await db.execute(select(Link.clicks).where(Link.short_code == code))).scalar_one()
        ev_cnt = (await db.execute(select(func.count(ClickEvent.id)).where(ClickEvent.short_code == code))).scalar_one()
    assert clicks == 10
    assert ev_cnt == 10


async def test_outbox_malformed_row_crash_restart_and_retention(client: httpx.AsyncClient):
    settings.analytics_backend = "outbox"
    hdrs = await register_and_auth(client, "obx@example.com")
    code = (await client.post("/api/links", json={"url": "https://example.com/obx"}, headers=hdrs)).json()["short_code"]

    for _ in range(5):
        assert (await client.get(f"/{code}")).status_code == 307

    # Inject 1 malformed outbox payload alongside the 5 valid events
    async with AsyncSessionLocal() as db:
        db.add(
            AnalyticsOutbox(
                event_id="malformed-obx-1",
                link_id=None,
                short_code=code,
                payload_json="{not-valid-json",
                status="pending",
                attempts=0,
                next_retry_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        await db.commit()

    # Simulate process crash: wipe ALL in-memory analytics buffer state before recovery flush
    analytics_buffer.reset_for_tests()
    flushed = await analytics_buffer.flush_all()
    assert flushed == 5

    async with AsyncSessionLocal() as db:
        clicks = (await db.execute(select(Link.clicks).where(Link.short_code == code))).scalar_one()
        dlq = (
            await db.execute(select(AnalyticsDeadLetter).where(AnalyticsDeadLetter.event_id == "malformed-obx-1"))
        ).scalar_one_or_none()
        # Add one pending old row and ensure cleanup_processed_outbox never deletes pending rows
        db.add(
            AnalyticsOutbox(
                event_id="old-pending-keep",
                link_id=None,
                short_code=code,
                payload_json="{}",
                status="pending",
                attempts=0,
                next_retry_at=datetime.now(UTC) + timedelta(hours=1),
                created_at=datetime.now(UTC) - timedelta(days=5),
            )
        )
        await db.commit()

    assert clicks == 5
    assert dlq is not None
    await analytics_buffer.cleanup_processed_outbox()
    async with AsyncSessionLocal() as db:
        still_pending = (
            await db.execute(select(AnalyticsOutbox).where(AnalyticsOutbox.event_id == "old-pending-keep"))
        ).scalar_one_or_none()
    assert still_pending is not None

    # Verify persist_events_idempotently supports shared session reuse (PG FOR UPDATE deadlock fix)
    ev = build_click_event(
        link_id=None,
        short_code=code,
        ip_address="2.2.2.2",
        user_agent="ua",
        referer=None,
        event_id="shared-sess-1",
    )
    async with AsyncSessionLocal() as db:
        persisted, deduped, _ = await persist_events_idempotently([ev], session=db, auto_commit=False)
        await db.commit()
    assert persisted == 1 and deduped == 0
    async with AsyncSessionLocal() as db:
        clicks_after = (await db.execute(select(Link.clicks).where(Link.short_code == code))).scalar_one()
    assert clicks_after == 6


async def test_concurrent_refresh_rotation_and_password_reset(client: httpx.AsyncClient):
    settings.expose_dev_tokens = True
    reg = await client.post(
        "/api/auth/register",
        json={"email": "raceauth@example.com", "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    refresh_tok = reg.json()["refresh_token"]

    # Concurrent double-use of same refresh token: strictly at most 1 succeeds
    r1, r2 = await asyncio.gather(
        client.post("/api/auth/refresh", json={"refresh_token": refresh_tok}),
        client.post("/api/auth/refresh", json={"refresh_token": refresh_tok}),
    )
    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [200, 401]

    # Reuse detection must have revoked even the newly issued sibling token
    winner_tok = (r1 if r1.status_code == 200 else r2).json()["refresh_token"]
    assert (await client.post("/api/auth/refresh", json={"refresh_token": winner_tok})).status_code == 401

    # Concurrent double-use of same password reset token: exactly 1 succeeds
    pr = await client.post("/api/auth/password-reset/request", json={"email": "raceauth@example.com"})
    reset_tok = pr.json()["dev_token"]
    p1, p2 = await asyncio.gather(
        client.post("/api/auth/password-reset/confirm", json={"token": reset_tok, "new_password": "NewPassword456!"}),
        client.post("/api/auth/password-reset/confirm", json={"token": reset_tok, "new_password": "OtherPassword789!"}),
    )
    assert sorted([p1.status_code, p2.status_code]) == [200, 400]
