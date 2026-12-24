"""Security hardening & edge-case tests for TOCTOU races, IDOR, RBAC, and outbox integrity."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import select, update

from app.api.routes.redirect import _password_page
from app.cache import invalidate_user_cache
from app.core.config import settings
from app.db import AsyncSessionLocal
from app.models import AnalyticsOutbox, User
from app.services.analytics_service import analytics_buffer, build_click_event
from tests.conftest import register_and_auth


async def test_outbox_malformed_row_does_not_corrupt_sibling_row_on_retry():
    settings.analytics_backend = "outbox"
    valid_ev = build_click_event(
        link_id=None,
        short_code="good1",
        ip_address="10.0.0.9",
        user_agent="ua",
        referer=None,
        event_id="ob-good-1",
    )
    async with AsyncSessionLocal() as db:
        db.add(
            AnalyticsOutbox(
                event_id="ob-bad-0",
                link_id=None,
                short_code="bad0",
                payload_json="{not-json",
                status="pending",
                attempts=0,
                next_retry_at=datetime.now(UTC),
            )
        )
        db.add(
            AnalyticsOutbox(
                event_id="ob-good-1",
                link_id=None,
                short_code="good1",
                payload_json=valid_ev.to_payload_json(),
                status="pending",
                attempts=0,
                next_retry_at=datetime.now(UTC),
            )
        )
        await db.commit()

    with patch(
        "app.services.analytics_service.persist_events_idempotently",
        new=AsyncMock(side_effect=RuntimeError("transient db error")),
    ):
        await analytics_buffer.process_outbox_once()

    async with AsyncSessionLocal() as db:
        rows = {
            r.event_id: r
            for r in (await db.execute(select(AnalyticsOutbox))).scalars().all()
        }
    # Bad row is dead-lettered once; GOOD row (not bad row!) receives attempts=1 retry
    assert rows["ob-bad-0"].status == "dead_lettered"
    assert rows["ob-bad-0"].attempts == 0
    assert rows["ob-good-1"].status == "pending"
    assert rows["ob-good-1"].attempts == 1


async def test_auth_lifecycle_toctou_and_cross_user_logout(client: httpx.AsyncClient):
    settings.expose_dev_tokens = True
    # Register + duplicate 409
    r_a = await client.post("/api/auth/register", json={"email": "toctou_a@example.com", "password": "StrongPass123!"})
    assert r_a.status_code == 201
    dup = await client.post("/api/auth/register", json={"email": "toctou_a@example.com", "password": "StrongPass123!"})
    assert dup.status_code == 409
    tok_a = r_a.json()
    hdrs_a = {"Authorization": f"Bearer {tok_a['access_token']}"}

    r_b = await client.post("/api/auth/register", json={"email": "toctou_b@example.com", "password": "StrongPass123!"})
    tok_b = r_b.json()
    hdrs_b = {"Authorization": f"Bearer {tok_b['access_token']}"}

    # Wrong login -> 401
    bad_login = await client.post(
        "/api/auth/login",
        data={"username": "toctou_a@example.com", "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401

    # User B calling logout with User A's refresh token must NOT revoke User A's session
    lo_b = await client.post("/api/auth/logout", json={"refresh_token": tok_a["refresh_token"]}, headers=hdrs_b)
    assert lo_b.status_code == 204
    # User A's refresh token still rotates cleanly!
    rot_1, rot_2 = await asyncio.gather(
        client.post("/api/auth/refresh", json={"refresh_token": tok_a["refresh_token"]}),
        client.post("/api/auth/refresh", json={"refresh_token": tok_a["refresh_token"]}),
    )
    statuses = sorted([rot_1.status_code, rot_2.status_code])
    assert statuses == [200, 401]

    # Password reset + replay rejection
    pr = await client.post("/api/auth/password-reset/request", json={"email": "toctou_a@example.com"})
    assert pr.status_code == 200
    reset_tok = pr.json()["dev_token"]
    c1, c2 = await asyncio.gather(
        client.post("/api/auth/password-reset/confirm", json={"token": reset_tok, "new_password": "NewStrongPass456!"}),
        client.post("/api/auth/password-reset/confirm", json={"token": reset_tok, "new_password": "NewStrongPass456!"}),
    )
    assert sorted([c1.status_code, c2.status_code]) == [200, 400]

    # Email verification + replay rejection
    ev_req = await client.post("/api/auth/verify-email/request", headers=hdrs_a)
    assert ev_req.status_code == 200
    vtok = ev_req.json()["dev_token"]
    v1, v2 = await asyncio.gather(
        client.post("/api/auth/verify-email/confirm", json={"token": vtok}),
        client.post("/api/auth/verify-email/confirm", json={"token": vtok}),
    )
    assert sorted([v1.status_code, v2.status_code]) == [200, 400]

    # API key concurrent rotation: only one succeeds, old key revoked
    ak = await client.post("/api/auth/api-keys", json={"name": "rot-race"}, headers=hdrs_a)
    assert ak.status_code == 201
    key_id = ak.json()["id"]
    rr1, rr2 = await asyncio.gather(
        client.post(f"/api/auth/api-keys/{key_id}/rotate", headers=hdrs_a),
        client.post(f"/api/auth/api-keys/{key_id}/rotate", headers=hdrs_a),
    )
    assert sorted([rr1.status_code, rr2.status_code]) == [200, 404]


async def test_bulk_create_domain_idor_and_reconciliation_rbac(client: httpx.AsyncClient):
    alice = await register_and_auth(client, "domalice@example.com")
    bob = await register_and_auth(client, "dombob@example.com")

    # Alice creates & verifies her custom domain
    dom = await client.post("/api/domains", json={"domain": "alice-bulk.example.org"}, headers=alice)
    assert dom.status_code == 201
    dom_id = dom.json()["id"]
    vtok = dom.json()["verification_token"]
    assert (await client.post(f"/api/domains/{dom_id}/verify?token={vtok}", headers=alice)).status_code == 200

    # Bob cannot attach Alice's verified domain in bulk link creation (404)
    idor = await client.post(
        "/api/links/bulk",
        json={"items": [{"url": "https://example.com/hijack", "domain_id": dom_id}]},
        headers=bob,
    )
    assert idor.status_code == 404

    # Alice CAN attach her own verified domain in bulk link creation (201)
    ok = await client.post(
        "/api/links/bulk",
        json={"items": [{"url": "https://example.com/ok", "domain_id": dom_id}]},
        headers=alice,
    )
    assert ok.status_code == 201

    # Non-admin user receives 403 on global pipeline reconciliation endpoint
    assert (await client.get("/api/analytics/pipeline/reconciliation", headers=alice)).status_code == 403
    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == "domalice@example.com").values(role="admin"))
        await db.commit()
    invalidate_user_cache("domalice@example.com")
    assert (await client.get("/api/analytics/pipeline/reconciliation", headers=alice)).status_code == 200


async def test_qr_download_header_and_password_page_html_escaping(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "qrsec@example.com")
    lr = await client.post("/api/links", json={"url": "https://example.com/qr", "custom_code": "qr_ok-1"}, headers=hdrs)
    assert lr.status_code == 201
    qr_resp = await client.get("/api/links/qr_ok-1/qr?format=svg&download=true", headers=hdrs)
    assert qr_resp.status_code == 200
    assert qr_resp.headers["content-disposition"] == 'attachment; filename="qr_ok-1.svg"'

    page = _password_page("x'&\"<>y", error=True).decode("utf-8")
    assert "<script" not in page
    assert "x&#x27;&amp;&quot;&lt;&gt;y" in page


async def test_admin_routes_and_error_paths(client: httpx.AsyncClient):
    user_hdrs = await register_and_auth(client, "reguser@example.com")
    admin_hdrs = await register_and_auth(client, "superadm@example.com")
    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == "superadm@example.com").values(role="admin"))
        await db.commit()
    invalidate_user_cache("superadm@example.com")

    # Regular user blocked from admin endpoints
    assert (await client.get("/api/admin/abuse/reports", headers=user_hdrs)).status_code == 403
    assert (await client.get("/api/admin/audit-logs", headers=user_hdrs)).status_code == 403
    assert (await client.get("/api/admin/blocklist", headers=user_hdrs)).status_code == 403

    # Duplicate blocklist -> 409, duplicate domain -> 409, missing admin report/link -> 404
    assert (
        await client.post("/api/admin/blocklist", json={"domain": "dup.example", "reason": "spam"}, headers=admin_hdrs)
    ).status_code == 201
    assert (
        await client.post("/api/admin/blocklist", json={"domain": "dup.example", "reason": "spam"}, headers=admin_hdrs)
    ).status_code == 409
    assert (
        await client.patch("/api/admin/abuse/reports/9999", json={"status": "actioned"}, headers=admin_hdrs)
    ).status_code == 404
    assert (await client.post("/api/admin/links/nope404/deactivate", headers=admin_hdrs)).status_code == 404
    assert (await client.get("/api/admin/audit-logs", headers=admin_hdrs)).status_code == 200

    assert (await client.post("/api/domains", json={"domain": "d1.example.org"}, headers=user_hdrs)).status_code == 201
    assert (await client.post("/api/domains", json={"domain": "d1.example.org"}, headers=user_hdrs)).status_code == 409
    assert (await client.get("/api/auth/api-keys", headers=user_hdrs)).status_code == 200
    assert (await client.delete("/api/auth/api-keys/9999", headers=user_hdrs)).status_code == 404
