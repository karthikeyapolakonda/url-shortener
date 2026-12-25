"""Regression tests for Run #9 remediations:
1. Alembic migration 20261225_0005 upgrade/downgrade + owner-isolation & query ordering.
2. Multi-worker analytics `_pending_by_code` isolation (no phantom click counts in streams/outbox modes).
3. Redis Streams outage -> outbox fallback -> drain -> exact event_id deduplication.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, func, inspect, select

from app.cache import RedisUnavailableError, redis_streams_gateway
from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models import AnalyticsOutbox, ClickEvent, Link, User
from app.repositories.url_repository import URLRepository
from app.services.analytics_service import (
    ClickAnalyticsBuffer,
    build_click_event,
    persist_events_idempotently,
)


def test_alembic_0005_list_links_indexes_upgrade_and_downgrade(tmp_path: Path):
    import os
    import subprocess
    import sys

    db_file = tmp_path / "mig0005.db"
    sync_url = f"sqlite:///{db_file.as_posix()}"
    async_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    backend_dir = Path(__file__).resolve().parents[2]
    env = {**os.environ, "DATABASE_URL": async_url}

    expected = {
        "ix_links_owner_created_id_desc",
        "ix_links_owner_active_created_id_desc",
        "ix_links_active_created_id_desc",
    }

    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, check=True)
    eng = create_engine(sync_url)
    try:
        idx_names = {idx["name"] for idx in inspect(eng).get_indexes("links")}
        assert expected.issubset(idx_names)
    finally:
        eng.dispose()

    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "20261221_0004"],
        cwd=backend_dir,
        env=env,
        check=True,
    )
    eng = create_engine(sync_url)
    try:
        idx_names = {idx["name"] for idx in inspect(eng).get_indexes("links")}
        assert expected.isdisjoint(idx_names)
    finally:
        eng.dispose()

    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, check=True)
    eng = create_engine(sync_url)
    try:
        idx_names = {idx["name"] for idx in inspect(eng).get_indexes("links")}
        assert expected.issubset(idx_names)
    finally:
        eng.dispose()


async def test_list_links_owner_isolation_and_deterministic_desc_order():
    async with AsyncSessionLocal() as db:
        u1 = User(email="idx-owner-1@example.com", hashed_password="x", is_active=True)
        u2 = User(email="idx-owner-2@example.com", hashed_password="x", is_active=True)
        db.add_all([u1, u2])
        await db.flush()
        same_ts = datetime.now(UTC) - timedelta(minutes=5)
        l1 = Link(
            owner_id=u1.id, short_code="idxu1a", original_url="https://example.com/1",
            is_active=True, created_at=same_ts,
        )
        l2 = Link(
            owner_id=u1.id, short_code="idxu1b", original_url="https://example.com/2",
            is_active=True, created_at=same_ts,
        )
        l3 = Link(
            owner_id=u1.id, short_code="idxu1c", original_url="https://example.com/3",
            is_active=False, created_at=same_ts + timedelta(seconds=1),
        )
        l4 = Link(
            owner_id=u2.id, short_code="idxu2a", original_url="https://example.com/4",
            is_active=True, created_at=same_ts + timedelta(seconds=10),
        )
        db.add_all([l1, l2, l3, l4])
        await db.commit()

        repo = URLRepository(db)
        total_all, all_u1 = await repo.list_links(u1.id, skip=0, limit=10)
        assert total_all == 3
        assert [row.short_code for row in all_u1] == ["idxu1c", "idxu1b", "idxu1a"]

        total_active, active_u1 = await repo.list_links(u1.id, skip=0, limit=10, is_active=True)
        assert total_active == 2
        assert [row.short_code for row in active_u1] == ["idxu1b", "idxu1a"]


async def test_pending_by_code_not_inflated_in_streams_or_outbox_modes(monkeypatch: pytest.MonkeyPatch):
    """Regression test for Run #9 phantom click deltas (14, 150, -49) across multi-worker API processes."""
    async with AsyncSessionLocal() as db:
        u = User(email="mw-pending@example.com", hashed_password="x", is_active=True)
        db.add(u)
        await db.flush()
        link = Link(owner_id=u.id, short_code="mwpnd1", original_url="https://example.com/mw", is_active=True, clicks=0)
        db.add(link)
        await db.commit()
        lid = link.id

    buf = ClickAnalyticsBuffer()

    # Streams mode: XADD succeeds -> must NOT inflate process-local _pending_by_code
    monkeypatch.setattr(settings, "analytics_backend", "streams")
    monkeypatch.setattr(settings, "analytics_delivery_policy", "durable")

    async def _fake_xadd(*_args, **_kwargs) -> str:
        return "1-0"

    with patch.object(redis_streams_gateway, "xadd", side_effect=_fake_xadd):
        assert (
            await buf.ingest_event(
                link_id=lid, short_code="mwpnd1", ip_address="1.2.3.4",
                user_agent="pytest", referer=None, event_id="mw-s-1",
            )
            is True
        )
    assert buf.pending_clicks("mwpnd1") == 0

    # Streams outage -> outbox fallback -> must NOT inflate process-local _pending_by_code
    async def _boom(*_args, **_kwargs) -> str:
        raise RedisUnavailableError("simulated outage")

    with patch.object(redis_streams_gateway, "xadd", side_effect=_boom):
        assert (
            await buf.ingest_event(
                link_id=lid, short_code="mwpnd1", ip_address="1.2.3.4",
                user_agent="pytest", referer=None, event_id="mw-obx-fb-1",
            )
            is True
        )
    assert buf.pending_clicks("mwpnd1") == 0

    # Outbox fallback row is durably stored, then drained cleanly with exact DB count = 1
    assert await buf.drain_outbox_fallback_once(force=True) >= 1
    async with AsyncSessionLocal() as db:
        outbox_row = (
            await db.execute(select(AnalyticsOutbox).where(AnalyticsOutbox.event_id == "mw-obx-fb-1"))
        ).scalar_one()
        assert outbox_row.status == "processed"
        ev_cnt = (
            await db.execute(select(func.count(ClickEvent.id)).where(ClickEvent.event_id == "mw-obx-fb-1"))
        ).scalar_one()
        clicks = (await db.execute(select(Link.clicks).where(Link.id == lid))).scalar_one()
    assert ev_cnt == 1 and clicks == 1

    # Duplicate replay of the exact same event_id persists 0 additional rows or clicks
    replay_ev = build_click_event(
        link_id=lid, short_code="mwpnd1", ip_address="1.2.3.4",
        user_agent="pytest", referer=None, event_id="mw-obx-fb-1",
    )
    persisted, deduped, _ = await persist_events_idempotently([replay_ev, replay_ev, replay_ev])
    assert persisted == 0 and deduped == 3
    async with AsyncSessionLocal() as db:
        ev_cnt2 = (
            await db.execute(select(func.count(ClickEvent.id)).where(ClickEvent.event_id == "mw-obx-fb-1"))
        ).scalar_one()
        clicks2 = (await db.execute(select(Link.clicks).where(Link.id == lid))).scalar_one()
    assert ev_cnt2 == 1 and clicks2 == 1
