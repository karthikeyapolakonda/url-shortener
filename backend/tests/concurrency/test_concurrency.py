import asyncio

import httpx

from app.cache import CachedLink, get_cache_stats, resolve_link_singleflight
from app.db import get_pool_stats
from app.services.analytics_service import analytics_buffer
from tests.conftest import register_and_auth


async def test_simultaneous_unique_and_duplicate_link_creation(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "conc@example.com")

    # 20 simultaneous random short-link creations -> all 201 and unique codes
    responses = await asyncio.gather(
        *(
            client.post("/api/links", json={"url": f"https://example.com/item/{i}"}, headers=headers)
            for i in range(20)
        )
    )
    assert all(r.status_code == 201 for r in responses), [r.status_code for r in responses]
    codes = [r.json()["short_code"] for r in responses]
    assert len(set(codes)) == 20

    # 10 simultaneous creations with identical custom_code -> exactly 1 wins (201), 9 get 409
    dup_responses = await asyncio.gather(
        *(
            client.post(
                "/api/links",
                json={"url": f"https://example.com/race/{i}", "custom_code": "racecode"},
                headers=headers,
            )
            for i in range(10)
        )
    )
    statuses = sorted(r.status_code for r in dup_responses)
    assert statuses.count(201) == 1
    assert statuses.count(409) == 9


async def test_concurrent_redirects_zero_click_loss(client: httpx.AsyncClient):
    headers = await register_and_auth(client, "redir@example.com")
    resp = await client.post(
        "/api/links",
        json={"url": "https://example.com/target", "custom_code": "viral99"},
        headers=headers,
    )
    assert resp.status_code == 201

    hits = await asyncio.gather(*(client.get("/viral99") for _ in range(100)))
    assert all(r.status_code == 307 for r in hits)
    assert await analytics_buffer.flush_all() == 100

    stats = await client.get("/api/links/viral99", headers=headers)
    assert stats.status_code == 200
    assert stats.json()["clicks"] == 100

    pool = get_pool_stats()
    assert pool["checked_out"] == 0


async def test_singleflight_coalesces_50_concurrent_misses():
    calls = 0

    async def slow_loader() -> CachedLink:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return CachedLink(
            link_id=9,
            short_code="stampede1",
            original_url="https://example.com/hot",
            is_active=True,
            expires_at_ts=None,
        )

    results = await asyncio.gather(
        *(resolve_link_singleflight("stampede1", slow_loader) for _ in range(50))
    )
    assert calls == 1
    assert len(results) == 50
    assert all(r is not None and r.original_url == "https://example.com/hot" for r in results)
    assert get_cache_stats()["singleflight_coalesced"] == 49
