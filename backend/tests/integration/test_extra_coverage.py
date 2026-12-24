"""Additional targeted coverage for quotas, DLQ admin inspection, HLL/eviction, and outbox retention."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import update

from app.cache import invalidate_user_cache, redis_cache_gateway, redis_streams_gateway
from app.cache.link_cache import _TTLLRUCache
from app.core.config import settings
from app.db import AsyncSessionLocal
from app.models import AnalyticsOutbox, User
from app.services.analytics_service import analytics_buffer
from tests.conftest import register_and_auth


async def test_l1_eviction_and_hll_unique_counters():
    cache = _TTLLRUCache(max_size=2, track_evictions=True)
    cache.set("a", 1, 60)
    cache.set("b", 2, 60)
    cache.set("c", 3, 60)
    assert len(cache) == 2 and cache.evictions == 1
    cache.set_max_size(1)
    assert len(cache) == 1 and cache.evictions == 2

    await redis_cache_gateway.pfadd("hll:test", "u1")
    await redis_cache_gateway.pfadd("hll:test", "u1")
    await redis_cache_gateway.pfadd("hll:test", "u2")
    assert await redis_cache_gateway.pfcount("hll:test") == 2


async def test_user_quota_blocklist_crud_dlq_and_outbox_retention(client: httpx.AsyncClient):
    user_hdrs = await register_and_auth(client, "quota@example.com")
    admin_hdrs = await register_and_auth(client, "adm2@example.com")
    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == "quota@example.com").values(max_links=2))
        await db.execute(update(User).where(User.email == "adm2@example.com").values(role="admin"))
        await db.commit()
    invalidate_user_cache("quota@example.com")
    invalidate_user_cache("adm2@example.com")

    for path, exp in (
        ("https://example.com/1", 201),
        ("https://example.com/2", 201),
        ("https://example.com/3", 429),
    ):
        assert (await client.post("/api/links", json={"url": path}, headers=user_hdrs)).status_code == exp

    # Blocklist list + delete + admin deactivate + DLQ + reconciliation endpoints
    await client.post(
        "/api/admin/blocklist",
        json={"domain": "spam.example", "reason": "spam"},
        headers=admin_hdrs,
    )
    bl = await client.get("/api/admin/blocklist", headers=admin_hdrs)
    assert len(bl.json()) == 1
    assert (await client.delete("/api/admin/blocklist/spam.example", headers=admin_hdrs)).status_code == 204
    assert (await client.delete("/api/admin/blocklist/missing.example", headers=admin_hdrs)).status_code == 404

    lr = await client.post("/api/links", json={"url": "https://example.com/admin-kill"}, headers=admin_hdrs)
    code = lr.json()["short_code"]
    assert (await client.post(f"/api/admin/links/{code}/deactivate", headers=admin_hdrs)).status_code == 200
    assert (await client.get("/api/admin/analytics/dlq", headers=admin_hdrs)).status_code == 200
    assert (await client.get("/api/analytics/pipeline/reconciliation", headers=admin_hdrs)).status_code == 200

    # Outbox retention deletes ONLY processed rows older than cutoff
    settings.analytics_backend = "outbox"
    await analytics_buffer.ingest_event(
        link_id=None, short_code=code, ip_address="10.0.0.1", user_agent="ua", referer=None, event_id="ret-keep-pend"
    )
    async with AsyncSessionLocal() as db:
        db.add(
            AnalyticsOutbox(
                event_id="ret-old-proc",
                link_id=None,
                short_code=code,
                payload_json="{}",
                status="processed",
                attempts=1,
                next_retry_at=datetime.now(UTC) - timedelta(hours=48),
                processed_at=datetime.now(UTC) - timedelta(hours=48),
            )
        )
        await db.commit()
    deleted = await analytics_buffer.cleanup_processed_outbox()
    assert deleted == 1
    # Pending row must remain untouched
    rec = await analytics_buffer.reconciliation()
    assert rec["outbox_pending_db"] == 1


async def test_streams_malformed_payload_goes_to_dlq(client: httpx.AsyncClient):
    settings.analytics_backend = "streams"
    await redis_streams_gateway.xgroup_create(settings.analytics_stream_key, settings.analytics_consumer_group)
    await redis_streams_gateway.xadd(
        settings.analytics_stream_key,
        {"event_id": "bad-json-1", "short_code": "bad", "payload": "{not-valid-json"},
    )
    n = await analytics_buffer.process_streams_once(reclaim_idle_ms=0)
    assert n == 1
    rec = await analytics_buffer.reconciliation()
    assert rec["dlq_unresolved_db"] >= 1
    assert (
        await redis_streams_gateway.xpending_count(settings.analytics_stream_key, settings.analytics_consumer_group)
        == 0
    )


async def test_analytics_day_granularity_and_domain_list_delete(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "daydom@example.com")
    d = await client.post("/api/domains", json={"domain": "short.example.net"}, headers=hdrs)
    dom_id = d.json()["id"]
    assert len((await client.get("/api/domains", headers=hdrs)).json()) == 1
    assert (await client.delete(f"/api/domains/{dom_id}", headers=hdrs)).status_code == 204
    assert (await client.get("/api/analytics/timeseries?granularity=day", headers=hdrs)).json() == []
