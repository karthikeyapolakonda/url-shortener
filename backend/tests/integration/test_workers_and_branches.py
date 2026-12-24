"""Integration tests for standalone workers, stream fallback/DLQ, and link filter/bulk branches."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import update

from app.cache import invalidate_user_cache, redis_streams_gateway
from app.core.config import settings
from app.db import AsyncSessionLocal
from app.models import User
from app.services.analytics_service import analytics_buffer
from app.workers import analytics_worker as aw_mod
from app.workers import cleanup_worker as cw_mod
from tests.conftest import register_and_auth


async def test_bulk_quota_blocked_domain_and_filters(client: httpx.AsyncClient):
    user_hdrs = await register_and_auth(client, "flt@example.com")
    admin_hdrs = await register_and_auth(client, "fltadmin@example.com")
    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == "flt@example.com").values(max_links=2))
        await db.execute(update(User).where(User.email == "fltadmin@example.com").values(role="admin"))
        await db.commit()
    invalidate_user_cache("flt@example.com")
    invalidate_user_cache("fltadmin@example.com")

    await client.post(
        "/api/admin/blocklist",
        json={"domain": "badbulk.example", "reason": "phish"},
        headers=admin_hdrs,
    )
    # Bulk blocked domain -> 403
    assert (
        await client.post(
            "/api/links/bulk",
            json={"items": [{"url": "https://badbulk.example/x"}]},
            headers=user_hdrs,
        )
    ).status_code == 403
    # Bulk exceeding max_links -> 429
    assert (
        await client.post(
            "/api/links/bulk",
            json={"items": [{"url": f"https://example.com/{i}"} for i in range(3)]},
            headers=user_hdrs,
        )
    ).status_code == 429

    # Create link with password, update to blocked domain -> 403, then clear password
    lr = await client.post(
        "/api/links",
        json={"url": "https://example.com/p", "password": "secret"},
        headers=user_hdrs,
    )
    code = lr.json()["short_code"]
    assert (
        await client.patch(f"/api/links/{code}", json={"url": "https://badbulk.example/x"}, headers=user_hdrs)
    ).status_code == 403
    upd = await client.patch(f"/api/links/{code}", json={"clear_password": True}, headers=user_hdrs)
    assert upd.status_code == 200 and upd.json()["has_password"] is False

    # Filter & sort query params
    fl = await client.get(
        "/api/links?is_active=true&expired=false&sort_by=short_code&sort_dir=asc",
        headers=user_hdrs,
    )
    assert fl.status_code == 200 and fl.json()["total"] == 1


async def test_streams_ingest_failure_falls_back_to_outbox(client: httpx.AsyncClient):
    settings.analytics_backend = "streams"
    settings.analytics_delivery_policy = "durable"
    hdrs = await register_and_auth(client, "fb@example.com")
    lr = await client.post("/api/links", json={"url": "https://example.com/fb"}, headers=hdrs)
    code = lr.json()["short_code"]

    with patch.object(redis_streams_gateway, "xadd", new=AsyncMock(side_effect=RuntimeError("redis down"))):
        ok = await analytics_buffer.ingest_event(
            link_id=None,
            short_code=code,
            ip_address="10.0.0.2",
            user_agent="ua",
            referer=None,
            event_id="fallback-evt-1",
        )
    assert ok is True
    rec = await analytics_buffer.reconciliation()
    assert rec["outbox_pending_db"] == 1


async def test_streams_retry_exhaustion_dlq():
    settings.analytics_backend = "streams"
    settings.analytics_max_retries = 2
    await redis_streams_gateway.xgroup_create(settings.analytics_stream_key, settings.analytics_consumer_group)
    await analytics_buffer.ingest_event(
        link_id=None, short_code="sdlq", ip_address="10.0.0.3", user_agent="ua", referer=None, event_id="s-dlq-1"
    )
    with patch(
        "app.services.analytics_service.persist_events_idempotently",
        new=AsyncMock(side_effect=RuntimeError("db down")),
    ):
        await analytics_buffer.process_streams_once(reclaim_idle_ms=0)
        await analytics_buffer.process_streams_once(reclaim_idle_ms=0)
    rec = await analytics_buffer.reconciliation()
    assert rec["dlq_unresolved_db"] >= 1
    assert (
        await redis_streams_gateway.xpending_count(settings.analytics_stream_key, settings.analytics_consumer_group)
        == 0
    )


async def test_standalone_worker_loops_start_and_stop_cleanly():
    settings.analytics_backend = "outbox"
    settings.analytics_flush_interval_ms = 50
    settings.expiration_cleanup_interval_seconds = 0.05

    class _ImmediateStop:
        def __init__(self) -> None:
            self._n = 0

        def is_set(self) -> bool:
            self._n += 1
            return self._n > 2

        def set(self) -> None:
            self._n = 10

        async def wait(self) -> None:
            await asyncio.sleep(0.01)

    with (
        patch.object(aw_mod.asyncio, "Event", return_value=_ImmediateStop()),
        patch.object(aw_mod, "close_database", new=AsyncMock()),
    ):
        await aw_mod.run_worker()

    with (
        patch.object(cw_mod.asyncio, "Event", return_value=_ImmediateStop()),
        patch.object(cw_mod, "close_database", new=AsyncMock()),
    ):
        await cw_mod.run_cleanup()
