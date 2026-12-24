"""Durability, crash-recovery, deduplication, retry exhaustion, DLQ, and reconciliation tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import func, select

from app.cache import redis_streams_gateway
from app.core.config import settings
from app.db import AsyncSessionLocal
from app.models import AnalyticsDeadLetter, AnalyticsOutbox, ClickEvent, Link
from app.services.analytics_service import analytics_buffer
from tests.conftest import register_and_auth


async def test_outbox_durable_ingestion_dedup_and_reconciliation(client: httpx.AsyncClient):
    settings.analytics_backend = "outbox"
    settings.analytics_delivery_policy = "durable"
    hdrs = await register_and_auth(client, "outbox@example.com")
    lr = await client.post("/api/links", json={"url": "https://example.com/durable"}, headers=hdrs)
    code = lr.json()["short_code"]

    # Ingest 20 redirects + 1 explicit duplicate event_id
    for _ in range(20):
        r = await client.get(f"/{code}")
        assert r.status_code == 307
    ok_orig = await analytics_buffer.ingest_event(
        link_id=None, short_code=code, ip_address="1.2.3.4", user_agent="ua", referer=None, event_id="dup-evt-1"
    )
    ok_dup = await analytics_buffer.ingest_event(
        link_id=None, short_code=code, ip_address="1.2.3.4", user_agent="ua", referer=None, event_id="dup-evt-1"
    )
    assert ok_orig and ok_dup

    # Simulate worker draining outbox after restart
    flushed = await analytics_buffer.flush_all()
    assert flushed == 21

    async with AsyncSessionLocal() as db:
        clicks = (await db.execute(select(Link.clicks).where(Link.short_code == code))).scalar_one()
        ev_cnt = (await db.execute(select(func.count(ClickEvent.id)).where(ClickEvent.short_code == code))).scalar_one()
        pending = (
            await db.execute(select(func.count(AnalyticsOutbox.id)).where(AnalyticsOutbox.status == "pending"))
        ).scalar_one()
    assert clicks == 21
    assert ev_cnt == 21
    assert pending == 0

    rec = await analytics_buffer.reconciliation()
    assert rec["balanced"] is True
    assert rec["unexplained_loss"] == 0
    assert rec["ingest_duplicates_suppressed"] == 1


async def test_outbox_retry_exhaustion_moves_event_to_dlq(client: httpx.AsyncClient):
    settings.analytics_backend = "outbox"
    settings.analytics_max_retries = 2
    settings.analytics_retry_base_ms = 1
    hdrs = await register_and_auth(client, "dlq@example.com")
    lr = await client.post("/api/links", json={"url": "https://example.com/fail"}, headers=hdrs)
    code = lr.json()["short_code"]

    assert (await client.get(f"/{code}")).status_code == 307

    with patch(
        "app.services.analytics_service.persist_events_idempotently",
        new=AsyncMock(side_effect=RuntimeError("simulated pg outage")),
    ):
        await analytics_buffer.process_outbox_once()
        # Reset retry timestamp so 2nd attempt executes immediately
        async with AsyncSessionLocal() as db:
            row = (await db.execute(select(AnalyticsOutbox))).scalar_one()
            row.next_retry_at = row.created_at
            await db.commit()
        await analytics_buffer.process_outbox_once()

    async with AsyncSessionLocal() as db:
        dlq_cnt = (await db.execute(select(func.count(AnalyticsDeadLetter.id)))).scalar_one()
        outbox_status = (await db.execute(select(AnalyticsOutbox.status))).scalar_one()
    assert dlq_cnt == 1
    assert outbox_status == "dead_lettered"

    rec = await analytics_buffer.reconciliation()
    assert rec["dead_lettered_total"] == 1
    assert rec["balanced"] is True


async def test_streams_consumer_group_crash_recovery_xautoclaim(client: httpx.AsyncClient):
    settings.analytics_backend = "streams"
    settings.analytics_delivery_policy = "durable"
    hdrs = await register_and_auth(client, "streams@example.com")
    lr = await client.post("/api/links", json={"url": "https://example.com/streams"}, headers=hdrs)
    code = lr.json()["short_code"]

    # Ingest 15 events into emulated Redis Stream
    for _ in range(15):
        assert (await client.get(f"/{code}")).status_code == 307

    # Simulate Consumer 1 reading 15 messages and CRASHING before XACK
    await redis_streams_gateway.xgroup_create(settings.analytics_stream_key, settings.analytics_consumer_group)
    leaked = await redis_streams_gateway.xreadgroup(
        settings.analytics_stream_key,
        settings.analytics_consumer_group,
        "crashed-worker-1",
        count=100,
    )
    assert len(leaked) == 15
    assert (
        await redis_streams_gateway.xpending_count(settings.analytics_stream_key, settings.analytics_consumer_group)
        == 15
    )

    # Consumer 2 recovers all 15 unacked entries via XAUTOCLAIM, persists to DB, and XACKs
    recovered = await analytics_buffer.process_streams_once(reclaim_idle_ms=0)
    assert recovered == 15
    assert (
        await redis_streams_gateway.xpending_count(settings.analytics_stream_key, settings.analytics_consumer_group)
        == 0
    )

    async with AsyncSessionLocal() as db:
        clicks = (await db.execute(select(Link.clicks).where(Link.short_code == code))).scalar_one()
    assert clicks == 15
    rec = await analytics_buffer.reconciliation()
    assert rec["balanced"] is True
    assert rec["unexplained_loss"] == 0
