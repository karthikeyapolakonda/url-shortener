import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import func, select

from app import models
from app.cache import (
    InMemoryRedis,
    RedisUnavailableError,
    get_cache_stats,
    get_cached_link,
    invalidate_link_cache,
    link_cache,
    redis_gateway,
)
from app.core.config import settings
from app.db import AsyncSessionLocal
from app.services.analytics_service import analytics_buffer
from app.workers.expiration_worker import expiration_worker
from tests.conftest import register_and_auth


async def test_full_link_crud_and_cache_invalidation(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "alice@example.com")

    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert (await client.get("/api/auth/me", headers=headers)).status_code == 200

    assert (
        await client.post("/api/auth/register", json={"email": "alice@example.com", "password": "StrongPassword123!"})
    ).status_code == 409
    assert (
        await client.post("/api/auth/login", data={"username": "alice@example.com", "password": "WrongPassword!"})
    ).status_code == 401
    assert (
        await client.post("/api/auth/login", data={"username": "alice@example.com", "password": "StrongPassword123!"})
    ).status_code == 200

    # Create
    created = await client.post(
        "/api/links",
        json={"url": "https://example.com/v1", "custom_code": "hello-1", "expires_in_days": 5},
        headers=headers,
    )
    assert created.status_code == 201
    assert created.json()["short_code"] == "hello-1"

    # Duplicate returns 409
    assert (
        await client.post(
            "/api/links",
            json={"url": "https://example.com/dup", "custom_code": "hello-1"},
            headers=headers,
        )
    ).status_code == 409

    # Reserved code returns 422 (verifies ValueError JSON serialization fix)
    assert (
        await client.post("/api/links", json={"url": "https://example.com", "custom_code": "metrics"}, headers=headers)
    ).status_code == 422

    # Redirect hits L1 cache + sets security & cache-control headers
    r1 = await client.get("/hello-1")
    r2 = await client.get("/hello-1")
    assert r1.status_code == 307 and r2.status_code == 307
    assert r1.headers["location"] == "https://example.com/v1"
    assert r1.headers["cache-control"] == settings.redirect_cache_control
    assert r1.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in r1.headers
    assert "x-request-id" in r1.headers

    # Stats include live unflushed buffered clicks
    assert (await client.get("/api/links/hello-1", headers=headers)).json()["clicks"] == 2
    assert await analytics_buffer.flush_all() == 2

    async with AsyncSessionLocal() as db:
        cnt = (
            await db.execute(select(func.count(models.ClickEvent.id)).where(models.ClickEvent.short_code == "hello-1"))
        ).scalar_one()
        assert cnt == 2

    # PATCH invalidates stale cache immediately
    updated = await client.patch(
        "/api/links/hello-1",
        json={"url": "https://example.com/v2", "clear_expiration": True},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["original_url"] == "https://example.com/v2"
    r3 = await client.get("/hello-1")
    assert r3.status_code == 307 and r3.headers["location"] == "https://example.com/v2"

    # Deactivate via PATCH blocks redirects
    assert (await client.patch("/api/links/hello-1", json={"is_active": False}, headers=headers)).status_code == 200
    assert (await client.get("/hello-1")).status_code == 404

    # Delete removes link & invalidates cache
    assert (await client.delete("/api/links/hello-1", headers=headers)).status_code == 204
    assert (await client.get("/api/links/hello-1", headers=headers)).status_code == 404


async def test_cache_hit_miss_negative_and_expired(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "cache@example.com")
    # Negative cache miss -> hit -> overwritten on create
    assert (await client.get("/missing-xyz")).status_code == 404
    assert (await client.get("/missing-xyz")).status_code == 404
    assert get_cache_stats()["l1"]["negative_hits"] >= 1

    await client.post(
        "/api/links",
        json={"url": "https://example.com/revived", "custom_code": "missing-xyz"},
        headers=headers,
    )
    assert (await client.get("/missing-xyz")).status_code == 307

    # L2 hit after clearing L1
    link_cache._l1_links.clear()
    r = await client.get("/missing-xyz")
    assert r.status_code == 307
    assert get_cache_stats()["l2"]["hits"] >= 1

    # Corrupt L2 JSON self-heals gracefully
    await redis_gateway.set("url:v1:link:badjson", "{corrupt", 60)
    found, entry = await get_cached_link("badjson")
    assert found is False and entry is None

    # Expired link returns 410
    async with AsyncSessionLocal() as db:
        link = (await db.execute(select(models.Link).where(models.Link.short_code == "missing-xyz"))).scalar_one()
        link.expires_at = datetime.now(UTC) - timedelta(hours=1)
        await db.commit()
    await invalidate_link_cache("missing-xyz")
    assert (await client.get("/missing-xyz")).status_code == 410


async def test_analytics_endpoints_and_expiration_worker(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "ana@example.com")
    c_hot = (
        await client.post(
            "/api/links",
            json={"url": "https://example.com/hot", "custom_code": "hot01"},
            headers=headers,
        )
    ).json()["short_code"]
    c_exp = (
        await client.post(
            "/api/links",
            json={"url": "https://example.com/exp", "custom_code": "exp01"},
            headers=headers,
        )
    ).json()["short_code"]

    for _ in range(3):
        assert (await client.get(f"/{c_hot}")).status_code == 307
    await analytics_buffer.flush_all()

    async with AsyncSessionLocal() as db:
        exp_link = (await db.execute(select(models.Link).where(models.Link.short_code == c_exp))).scalar_one()
        exp_link.expires_at = datetime.now(UTC) - timedelta(minutes=10)
        await db.commit()

    summary = await client.get("/api/analytics/summary?top_limit=5", headers=headers)
    assert summary.status_code == 200
    s = summary.json()
    assert s["total_urls"] == 2
    assert s["active_urls"] == 1
    assert s["expired_urls"] == 1
    assert s["total_redirects"] == 3
    assert s["top_links"][0]["short_code"] == "hot01"

    popular = await client.get("/api/analytics/popular?limit=5", headers=headers)
    assert popular.status_code == 200 and popular.json()[0]["short_code"] == "hot01"

    # Batched expiration cleanup is idempotent & invalidates cache
    cleaned_first = await expiration_worker.run_once()
    cleaned_second = await expiration_worker.run_once()
    assert cleaned_first == 1
    assert cleaned_second == 0
    assert (await client.get(f"/{c_exp}")).status_code == 404


async def test_analytics_flush_handles_deleted_link_fk(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "fk@example.com")
    await client.post("/api/links", json={"url": "https://example.com/keep", "custom_code": "keep1"}, headers=headers)
    await client.post("/api/links", json={"url": "https://example.com/drop", "custom_code": "drop1"}, headers=headers)

    assert (await client.get("/keep1")).status_code == 307
    assert (await client.get("/drop1")).status_code == 307
    assert (await client.delete("/api/links/drop1", headers=headers)).status_code == 204

    assert await analytics_buffer.flush_all() == 1
    assert (await client.get("/api/links/keep1", headers=headers)).json()["clicks"] == 1


async def test_rate_limit_circuit_breaker_health_and_metrics(client: httpx.AsyncClient, monkeypatch):
    settings.register_rate_limit_per_minute = 2
    settings.trust_proxy_headers = False
    for i in range(2):
        assert (
            await client.post(
                "/api/auth/register",
                json={"email": f"rl{i}@example.com", "password": "StrongPassword123!"},
                headers={"X-Forwarded-For": f"1.2.3.{i + 1}"},
            )
        ).status_code == 201
    blocked = await client.post(
        "/api/auth/register",
        json={"email": "rl99@example.com", "password": "StrongPassword123!"},
        headers={"X-Forwarded-For": "9.9.9.9"},
    )
    assert blocked.status_code == 429 and "retry-after" in blocked.headers

    # Bounded InMemoryRedis eviction & atomic increment
    mem = InMemoryRedis(max_keys=4)
    for i in range(8):
        await mem.set(f"k{i}", f"v{i}", ex=60)
    assert await mem.get("k0") is None and await mem.get("k7") == "v7"
    c1, t1 = await mem.increment("r:1", 30)
    assert c1 == 1 and 1 <= t1 <= 30

    # Redis circuit breaker opens on consecutive failures and recovers
    settings.redis_circuit_breaker_threshold = 2
    settings.redis_circuit_breaker_cooldown_seconds = 0.05
    redis_gateway.reset_for_tests()
    failing = AsyncMock()
    failing.get = AsyncMock(side_effect=ConnectionError("down"))
    redis_gateway._client = failing
    with pytest.raises(ConnectionError):
        await redis_gateway.get("x")
    with pytest.raises(ConnectionError):
        await redis_gateway.get("x")
    assert redis_gateway.circuit_state == "open"
    with pytest.raises(RedisUnavailableError):
        await redis_gateway.get("x")
    assert failing.get.call_count == 2
    await asyncio.sleep(0.06)
    failing.get = AsyncMock(return_value="ok")
    assert await redis_gateway.get("x") == "ok"
    assert redis_gateway.circuit_state == "closed"

    # Health, metrics, ops stats & cardinality safety
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).status_code == 200
    assert (await client.head("/health")).status_code == 200

    await client.get("/scan/bot/random-path-999")
    metrics_text = (await client.get("/metrics")).text
    for metric in (
        "http_requests_total",
        "http_request_duration_seconds",
        "cache_requests_total",
        "db_queries_total",
        "analytics_events_enqueued_total",
        "expiration_worker_runs_total",
        'path="__unmatched__"',
    ):
        assert metric in metrics_text, f"Missing {metric}"
    assert "random-path-999" not in metrics_text

    ops = (await client.get("/api/ops/stats")).json()
    assert "database_queries" in ops and "expiration_worker" in ops and "database_url" not in ops

    # Degraded readiness returns 503
    monkeypatch.setattr(redis_gateway, "ping", AsyncMock(side_effect=ConnectionError("down")))
    assert (await client.get("/health/ready")).status_code == 503


async def test_db_only_mode_background_workers_and_hard_delete(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "worker@example.com")
    # Force cache-disabled DB-only redirect path
    settings.cache_enabled = False
    settings.analytics_flush_interval_ms = 40
    settings.expiration_cleanup_interval_seconds = 0.05
    settings.expiration_hard_delete = True

    resp = await client.post("/api/links", json={"url": "https://example.com/dbonly"}, headers=headers)
    assert resp.status_code == 201
    code = resp.json()["short_code"]

    # List endpoint pagination
    listing = await client.get("/api/links?skip=0&limit=10", headers=headers)
    assert listing.status_code == 200 and listing.json()["total"] == 1

    # Start both background tasks, trigger redirect + expired link cleanup
    analytics_buffer.start()
    expiration_worker.start()
    try:
        assert analytics_buffer.is_running and expiration_worker.is_running
        assert (await client.get(f"/{code}")).status_code == 307
        await asyncio.sleep(0.15)
    finally:
        await expiration_worker.stop()
        await analytics_buffer.stop()

    assert (await client.get(f"/api/links/{code}", headers=headers)).json()["clicks"] == 1

    # Expire and verify hard_delete=True removes the row
    async with AsyncSessionLocal() as db:
        link = (await db.execute(select(models.Link).where(models.Link.short_code == code))).scalar_one()
        link.expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()

    assert await expiration_worker.run_once() == 1
    assert (await client.get(f"/api/links/{code}", headers=headers)).status_code == 404
    assert expiration_worker.stats()["cleaned_total"] == 1

    # Verify Redis-disabled mode gracefully returns 503-free readiness ("disabled")
    settings.redis_enabled = False
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"]["redis"] == "disabled"
    assert (await client.get(f"/{code}")).status_code == 404


async def test_auth_invalid_token_and_in_memory_redis_ops(client: httpx.AsyncClient):
    assert (await client.get("/api/auth/me", headers={"Authorization": "Bearer bad-token"})).status_code == 401
    mem = InMemoryRedis(max_keys=10)
    await mem.set("a", "1")
    assert await mem.ttl("a") == -1
    await mem.expire("a", 20)
    assert 1 <= await mem.ttl("a") <= 20
    assert await mem.incr("cnt") == 1
    await mem.delete("a")
    assert await mem.ttl("a") == -2
    assert await mem.ping() is True
    await mem.close()


async def test_bulk_create_keyset_pagination_and_prewarm(client: httpx.AsyncClient):
    from app.services.url_service import prewarm_top_links

    headers = await register_and_auth(client, "bulk@example.com")
    batch = [{"url": f"https://example.com/bulk/{i}"} for i in range(15)]
    resp = await client.post("/api/links/bulk", json={"items": batch}, headers=headers)
    assert resp.status_code == 201
    assert resp.json()["created"] == 15

    # Duplicate custom codes inside one bulk batch return 409
    dup_batch = [
        {"url": "https://example.com/a", "custom_code": "same1"},
        {"url": "https://example.com/b", "custom_code": "same1"},
    ]
    assert (await client.post("/api/links/bulk", json={"items": dup_batch}, headers=headers)).status_code == 409

    # Walk all 15 rows using O(log N) keyset cursor pagination (page size 6 -> 6, 6, 3)
    page1 = (await client.get("/api/links?limit=6&include_total=false", headers=headers)).json()
    assert len(page1["items"]) == 6 and page1["has_more"] is True and page1["next_cursor"]
    page2 = (
        await client.get(f"/api/links?limit=6&cursor={page1['next_cursor']}", headers=headers)
    ).json()
    assert len(page2["items"]) == 6 and page2["has_more"] is True
    page3 = (
        await client.get(f"/api/links?limit=6&cursor={page2['next_cursor']}", headers=headers)
    ).json()
    assert len(page3["items"]) == 3 and page3["has_more"] is False
    seen = {item["short_code"] for p in (page1, page2, page3) for item in p["items"]}
    assert len(seen) == 15

    # Invalid cursor returns 422
    assert (await client.get("/api/links?cursor=not-a-valid-cursor", headers=headers)).status_code == 422

    # Startup prewarm loads active top links into L1+L2
    link_cache._l1_links.clear()
    warmed = await prewarm_top_links(limit=10)
    assert warmed == 10


async def test_pubsub_invalidation_echo_suppression_and_redirect_429(client: httpx.AsyncClient):
    import json

    from app.cache import CachedLink, cache_link_entry, evict_local_l1, invalidation_bus

    # Pub/Sub bus evicts peer invalidations and ignores self-echoes
    await cache_link_entry(
        CachedLink(
            link_id=1,
            short_code="peer1",
            original_url="https://example.com/peer",
            is_active=True,
            expires_at_ts=None,
        )
    )
    invalidation_bus.start(evict_local_l1)
    assert invalidation_bus.handle_raw_message(
        json.dumps({"origin": invalidation_bus._node_id, "codes": ["peer1"]})
    ) == 0
    assert (await get_cached_link("peer1"))[0] is True

    assert invalidation_bus.handle_raw_message(
        json.dumps({"origin": "other-replica", "codes": ["peer1"]})
    ) == 1
    # Evicts local L1 only (peer replica already invalidated L2 Redis)
    assert link_cache._l1_links.get("peer1")[0] is False
    await invalidate_link_cache("peer1")

    # Verify FastRedirectASGIMiddleware enforces 429 + headers cleanly
    settings.redirect_rate_limit_per_minute = 2
    assert (await client.get("/peer1")).status_code == 404
    assert (await client.get("/peer1")).status_code == 404
    r429 = await client.get("/peer1")
    assert r429.status_code == 429
    assert "retry-after" in r429.headers
    assert "x-request-id" in r429.headers


async def test_distributed_lock_and_analytics_raw_sampling(client: httpx.AsyncClient):
    from app.workers.expiration_worker import expiration_worker as worker

    # Distributed lock prevents a second owner from acquiring until released
    assert await redis_gateway.acquire_lock("lock:test", "node-a", 30) is True
    assert await redis_gateway.acquire_lock("lock:test", "node-b", 30) is False
    assert await redis_gateway.release_lock("lock:test", "node-b") is False
    assert await redis_gateway.release_lock("lock:test", "node-a") is True
    assert await redis_gateway.acquire_lock("lock:test", "node-b", 30) is True
    await redis_gateway.release_lock("lock:test", "node-b")
    assert worker.stats()["leader_lock_key"] == "lock:v1:expiration_worker"

    # Raw-event sampling=0.0 skips click_events inserts while keeping exact aggregate clicks
    headers = await register_and_auth(client, "sample@example.com")
    code = (
        await client.post("/api/links", json={"url": "https://example.com/s", "custom_code": "samp1"}, headers=headers)
    ).json()["short_code"]
    settings.analytics_raw_event_sample_rate = 0.0
    for _ in range(5):
        assert (await client.get(f"/{code}")).status_code == 307
    assert await analytics_buffer.flush_all() == 5
    assert (await client.get(f"/api/links/{code}", headers=headers)).json()["clicks"] == 5
    async with AsyncSessionLocal() as db:
        raw_cnt = (
            await db.execute(select(func.count(models.ClickEvent.id)).where(models.ClickEvent.short_code == code))
        ).scalar_one()
        assert raw_cnt == 0


