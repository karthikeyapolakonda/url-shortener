"""Regression tests for concurrency, batching, caching, and atomic dedup optimizations."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import patch

from sqlalchemy import func, select
from starlette.requests import Request

from app.api.dependencies.auth import get_current_user
from app.cache import cache_link_entry, redis_cache_gateway, redis_streams_gateway, resolve_link_singleflight
from app.cache.link_cache import CachedLink, get_cached_link
from app.core.config import settings
from app.core.security import hash_password, hash_token
from app.db import AsyncSessionLocal
from app.models import APIKey, BlockedDomain, ClickEvent, Link, User
from app.monitoring.metrics import get_db_query_counts, reset_db_query_counts
from app.repositories.url_repository import URLRepository
from app.schemas import LinkBulkCreate, LinkCreate
from app.services.analytics_service import analytics_buffer, build_click_event, persist_events_idempotently
from app.services.url_service import URLService
from app.utils.privacy import extract_referrer_domain, hash_ip, parse_user_agent


def test_privacy_cached_helpers_respect_salt_and_parse_accurately(monkeypatch):
    monkeypatch.setattr(settings, "analytics_ip_hash_salt", "salt-alpha")
    h1 = hash_ip("198.51.100.10")
    h1_again = hash_ip("198.51.100.10")
    assert h1 == h1_again and h1 is not None
    monkeypatch.setattr(settings, "analytics_ip_hash_salt", "salt-beta")
    h2 = hash_ip("198.51.100.10")
    assert h2 != h1

    assert parse_user_agent("curl/8.4.0") == ("bot", "other", "bot")
    assert parse_user_agent("Mozilla/5.0 (iPad; CPU OS 17_0) Safari/604.1") == ("safari", "ios", "tablet")
    assert parse_user_agent("Mozilla/5.0 (Linux; Android 14; Mobile) Chrome/130.0") == ("chrome", "android", "mobile")
    assert extract_referrer_domain("https://News.Example.com/post?x=1") == "news.example.com"


async def test_bulk_create_and_delete_eliminate_n_plus_one():
    async with AsyncSessionLocal() as db:
        user = User(email="bulkopt@example.com", hashed_password=hash_password("StrongPass123!"), max_links=500)
        db.add(user)
        await db.commit()
        await db.refresh(user)
        db.add(BlockedDomain(domain="blocked.example", reason="spam", created_by=user.id))
        await db.commit()

        svc = URLService(URLRepository(db))
        payload = LinkBulkCreate(items=[LinkCreate(url=f"https://example.com/o/{i}") for i in range(50)])

        reset_db_query_counts()
        created = await svc.bulk_create_links(payload, user)
        create_counts = get_db_query_counts()
        assert created.created == 50
        # 1 link count + 1 batched blocked_domains IN query + 1 multi-row INSERT ... RETURNING
        assert create_counts["SELECT"] == 2
        assert create_counts["INSERT"] == 1

        codes = [item.short_code for item in created.items]
        reset_db_query_counts()
        deleted = await svc.bulk_delete_links(user.id, codes)
        del_counts = get_db_query_counts()
        assert deleted.deleted == 50
        assert del_counts["SELECT"] == 0
        assert del_counts["DELETE"] == 1


async def test_atomic_click_event_dedup_prevents_concurrent_double_count():
    async with AsyncSessionLocal() as db:
        user = User(email="dedup@example.com", hashed_password=hash_password("StrongPass123!"))
        db.add(user)
        await db.commit()
        await db.refresh(user)
        link = Link(owner_id=user.id, short_code="atom1", original_url="https://example.com/atom")
        db.add(link)
        await db.commit()
        await db.refresh(link)
        link_id = link.id

    events = [
        build_click_event(
            link_id=link_id,
            short_code="atom1",
            ip_address=f"10.0.0.{i}",
            user_agent="Mozilla/5.0 Chrome/130.0",
            referer=None,
            event_id=f"atomic-evt-{i}",
        )
        for i in range(5)
    ]

    reset_db_query_counts()
    persisted, deduped, skipped = await persist_events_idempotently(events)
    q = get_db_query_counts()
    assert (persisted, deduped, skipped) == (5, 0, 0)
    # No preliminary SELECT ... IN (...) round-trip when atomic ON CONFLICT DO NOTHING RETURNING is active
    assert q["SELECT"] == 0

    # Concurrent replay of the exact same batch must insert 0 rows and add 0 clicks
    res_a, res_b = await asyncio.gather(
        persist_events_idempotently(events),
        persist_events_idempotently(events),
    )
    assert res_a[0] == 0 and res_b[0] == 0
    assert res_a[1] == 5 and res_b[1] == 5

    async with AsyncSessionLocal() as db:
        clicks = (await db.execute(select(Link.clicks).where(Link.id == link_id))).scalar_one()
        ev_cnt = (await db.execute(select(func.count(ClickEvent.id)).where(ClickEvent.link_id == link_id))).scalar_one()
    assert clicks == 5 and ev_cnt == 5


async def test_api_key_auth_joins_user_and_throttles_last_used_at():
    raw_key = "stb_unit_api_key_secret_987654"
    async with AsyncSessionLocal() as db:
        user = User(email="akopt@example.com", hashed_password=hash_password("StrongPass123!"))
        db.add(user)
        await db.commit()
        await db.refresh(user)
        db.add(APIKey(user_id=user.id, name="opt", key_prefix="stb_unit", key_hash=hash_token(raw_key)))
        await db.commit()

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/links",
        "headers": [(b"x-api-key", raw_key.encode("ascii"))],
        "query_string": b"",
    }
    reset_db_query_counts()
    for _ in range(10):
        u = await get_current_user(Request(scope), token=None)
        assert u.email == "akopt@example.com"
    q = get_db_query_counts()
    # 10 JOIN SELECTs (1 per call instead of 2), only 1 initial last_used_at UPDATE
    assert q["SELECT"] == 10
    assert q["UPDATE"] == 1


async def test_streams_caches_group_throttles_reclaim_and_recovers_nogroup():
    settings.analytics_backend = "streams"
    orig_xgc = redis_streams_gateway.xgroup_create
    orig_xac = redis_streams_gateway.xautoclaim
    orig_xrg = redis_streams_gateway.xreadgroup
    calls = {"xgc": 0, "xac": 0, "xrg": 0}

    async def w_xgc(*a, **kw):
        calls["xgc"] += 1
        return await orig_xgc(*a, **kw)

    async def w_xac(*a, **kw):
        calls["xac"] += 1
        return await orig_xac(*a, **kw)

    async def w_xrg(*a, **kw):
        calls["xrg"] += 1
        if calls["xrg"] == 3:
            raise RuntimeError("NOGROUP No such key")
        return await orig_xrg(*a, **kw)

    with (
        patch.object(redis_streams_gateway, "xgroup_create", side_effect=w_xgc),
        patch.object(redis_streams_gateway, "xautoclaim", side_effect=w_xac),
        patch.object(redis_streams_gateway, "xreadgroup", side_effect=w_xrg),
    ):
        for i in range(5):
            await analytics_buffer.ingest_event(
                link_id=None,
                short_code="strmopt",
                ip_address="10.0.0.1",
                user_agent="ua",
                referer=None,
                event_id=f"so-{i}",
            )
            await analytics_buffer.process_streams_once()

    # 1 initial xgroup_create + 1 recovery create after NOGROUP (not 5!)
    assert calls["xgc"] == 2
    # Periodic reclaim runs once initially, not on every busy tick
    assert calls["xac"] == 1


async def test_singleflight_unblocks_waiters_before_slow_l2_set():
    l2_started = asyncio.Event()
    release_l2 = asyncio.Event()
    orig_set = redis_cache_gateway.set_if_unfenced

    async def slow_set(key: str, fence_key: str, value: object, ttl: int) -> bool:
        l2_started.set()
        await release_l2.wait()
        return await orig_set(key, fence_key, value, ttl)

    async def loader() -> CachedLink:
        await asyncio.sleep(0.01)
        return CachedLink(
            link_id=9,
            short_code="sfwait",
            original_url="https://example.com/sf",
            is_active=True,
            expires_at_ts=datetime.now(UTC).timestamp() + 3600,
        )

    with patch.object(redis_cache_gateway, "set_if_unfenced", side_effect=slow_set):
        leader = asyncio.create_task(resolve_link_singleflight("sfwait", loader))
        await asyncio.sleep(0.002)
        waiter = asyncio.create_task(resolve_link_singleflight("sfwait", loader))
        await l2_started.wait()
        # Waiter resolves immediately from L1 before slow L2 Redis SET finishes!
        w_res = await asyncio.wait_for(waiter, timeout=0.5)
        assert w_res is not None and w_res.original_url == "https://example.com/sf"
        assert (await get_cached_link("sfwait"))[0] is True
        release_l2.set()
        l_res = await leader
        assert l_res is not None
    await cache_link_entry(l_res)
