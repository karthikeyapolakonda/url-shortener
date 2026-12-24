from __future__ import annotations

import httpx
from sqlalchemy import select, update

from app.cache import invalidate_user_cache
from app.db import AsyncSessionLocal
from app.models import ClickEvent, User
from app.services.analytics_service import analytics_buffer
from tests.conftest import register_and_auth


async def test_refresh_rotation_reuse_detection_and_logout(client: httpx.AsyncClient):
    reg = await client.post("/api/auth/register", json={"email": "rot@example.com", "password": "StrongPassword123!"})
    assert reg.status_code == 201
    data = reg.json()
    access1 = data["access_token"]
    refresh1 = data["refresh_token"]
    assert refresh1

    # Rotate refresh token
    rot = await client.post("/api/auth/refresh", json={"refresh_token": refresh1})
    assert rot.status_code == 200
    refresh2 = rot.json()["refresh_token"]
    access2 = rot.json()["access_token"]
    assert refresh2 != refresh1

    # Reusing refresh1 triggers reuse detection and revokes refresh2 too
    reuse = await client.post("/api/auth/refresh", json={"refresh_token": refresh1})
    assert reuse.status_code == 401
    revoked_check = await client.post("/api/auth/refresh", json={"refresh_token": refresh2})
    assert revoked_check.status_code == 401

    # Logout revokes access JTI in Redis
    out = await client.post("/api/auth/logout", json={}, headers={"Authorization": f"Bearer {access2}"})
    assert out.status_code == 204
    me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {access2}"})
    assert me.status_code == 401
    # Old access1 still distinct
    assert access1 != access2


async def test_password_reset_and_email_verification(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "verify@example.com")
    vr = await client.post("/api/auth/verify-email/request", headers=hdrs)
    assert vr.status_code == 200
    vtok = vr.json()["dev_token"]
    vc = await client.post("/api/auth/verify-email/confirm", json={"token": vtok})
    assert vc.status_code == 200

    me = await client.get("/api/auth/me", headers=hdrs)
    assert me.json()["is_verified"] is True

    pr = await client.post("/api/auth/password-reset/request", json={"email": "verify@example.com"})
    assert pr.status_code == 200
    rtok = pr.json()["dev_token"]
    pc = await client.post(
        "/api/auth/password-reset/confirm",
        json={"token": rtok, "new_password": "NewStrongPassword456!"},
    )
    assert pc.status_code == 200

    login_old = await client.post(
        "/api/auth/login",
        data={"username": "verify@example.com", "password": "StrongPassword123!"},
    )
    assert login_old.status_code == 401
    login_new = await client.post(
        "/api/auth/login",
        data={"username": "verify@example.com", "password": "NewStrongPassword456!"},
    )
    assert login_new.status_code == 200


async def test_api_keys_lifecycle_and_auth(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "apikey@example.com")
    ck = await client.post("/api/auth/api-keys", json={"name": "CI Bot"}, headers=hdrs)
    assert ck.status_code == 201
    key_id = ck.json()["id"]
    raw_key = ck.json()["api_key"]
    assert raw_key.startswith("stb_")

    # Authenticate via X-API-Key
    r_link = await client.post(
        "/api/links",
        json={"url": "https://example.com/via-api-key"},
        headers={"X-API-Key": raw_key},
    )
    assert r_link.status_code == 201

    listed = await client.get("/api/auth/api-keys", headers=hdrs)
    assert len(listed.json()) == 1
    assert "api_key" not in listed.json()[0]

    # Rotate revokes old key and returns new active key
    rot = await client.post(f"/api/auth/api-keys/{key_id}/rotate", headers=hdrs)
    assert rot.status_code == 200
    new_key = rot.json()["api_key"]
    assert (await client.get("/api/auth/me", headers={"X-API-Key": raw_key})).status_code == 401
    assert (await client.get("/api/auth/me", headers={"X-API-Key": new_key})).status_code == 200

    # Revoke new key
    del_r = await client.delete(f"/api/auth/api-keys/{rot.json()['id']}", headers=hdrs)
    assert del_r.status_code == 204
    assert (await client.get("/api/auth/me", headers={"X-API-Key": new_key})).status_code == 401


async def test_idempotency_metadata_filter_bulk_delete_optimistic_lock_and_qr(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "links@example.com")

    # Idempotency-Key deduplicates retried POSTs
    r1 = await client.post(
        "/api/v1/links",
        json={"url": "https://example.com/docs", "title": "Docs", "tags": "eng,api"},
        headers={**hdrs, "Idempotency-Key": "req-abc-123"},
    )
    r2 = await client.post(
        "/api/v1/links",
        json={"url": "https://example.com/docs", "title": "Docs", "tags": "eng,api"},
        headers={**hdrs, "Idempotency-Key": "req-abc-123"},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["short_code"] == r2.json()["short_code"]
    code = r1.json()["short_code"]

    # Search & tag filter
    sr = await client.get("/api/v1/links?q=Docs&tag=eng&sort_by=clicks&sort_dir=desc", headers=hdrs)
    assert sr.status_code == 200 and sr.json()["total"] == 1

    # Optimistic concurrency control
    p_stale = await client.patch(
        f"/api/links/{code}",
        json={"title": "Updated", "expected_version": 99},
        headers=hdrs,
    )
    assert p_stale.status_code == 409
    p_ok = await client.patch(
        f"/api/links/{code}",
        json={"title": "Updated", "expected_version": 1},
        headers=hdrs,
    )
    assert p_ok.status_code == 200 and p_ok.json()["version"] == 2

    # QR code generation SVG & PNG (cached repeat)
    qr_svg = await client.get(f"/api/links/{code}/qr?format=svg&size=256", headers=hdrs)
    assert qr_svg.status_code == 200 and "image/svg+xml" in qr_svg.headers["content-type"]
    qr_png = await client.get(f"/api/links/{code}/qr?format=png&size=256&download=true", headers=hdrs)
    assert qr_png.status_code == 200 and qr_png.content.startswith(b"\x89PNG")
    assert "attachment" in qr_png.headers["content-disposition"]

    # Bulk delete
    r_extra = await client.post("/api/links", json={"url": "https://example.com/del-me"}, headers=hdrs)
    del_bulk = await client.request(
        "DELETE",
        "/api/links/bulk",
        json={"short_codes": [code, r_extra.json()["short_code"]]},
        headers=hdrs,
    )
    assert del_bulk.status_code == 200 and del_bulk.json()["deleted"] == 2


async def test_password_protected_link_and_custom_domain(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "pw@example.com")
    dom = await client.post("/api/domains", json={"domain": "go.example.org"}, headers=hdrs)
    assert dom.status_code == 201
    dom_id = dom.json()["id"]
    vtok = dom.json()["verification_token"]

    # Unverified domain rejected
    unver = await client.post(
        "/api/links",
        json={"url": "https://example.com/x", "domain_id": dom_id},
        headers=hdrs,
    )
    assert unver.status_code == 404

    # Verify with right token
    bad = await client.post(f"/api/domains/{dom_id}/verify?token=wrong", headers=hdrs)
    assert bad.status_code == 400
    good = await client.post(f"/api/domains/{dom_id}/verify?token={vtok}", headers=hdrs)
    assert good.status_code == 200 and good.json()["is_verified"] is True

    # Password-protected link
    lr = await client.post(
        "/api/links",
        json={"url": "https://example.com/secret", "password": "MySecretPassword", "domain_id": dom_id},
        headers=hdrs,
    )
    assert lr.status_code == 201 and lr.json()["has_password"] is True
    code = lr.json()["short_code"]

    assert (await client.get(f"/{code}")).status_code == 401
    assert (await client.get(f"/{code}?password=wrong")).status_code == 401
    ok_q = await client.get(f"/{code}?password=MySecretPassword")
    assert ok_q.status_code == 307 and ok_q.headers["location"] == "https://example.com/secret"
    ok_post = await client.post(f"/{code}/unlock", data={"password": "MySecretPassword"})
    assert ok_post.status_code == 307


async def test_analytics_timeseries_breakdown_privacy_and_csv_export(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "an@example.com")
    lr = await client.post(
        "/api/links",
        json={"url": "https://example.com/track", "title": "=CMD('evil')"},
        headers=hdrs,
    )
    code = lr.json()["short_code"]

    ua_chrome = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0 Safari/537.36"
    ua_mob = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148 Safari/604.1"
    for ua, ref in ((ua_chrome, "https://news.ycombinator.com/item?id=1"), (ua_mob, "https://github.com/org/repo")):
        resp = await client.get(f"/{code}", headers={"User-Agent": ua, "Referer": ref})
        assert resp.status_code == 307
    await analytics_buffer.flush_all()

    # Verify raw IP was NOT stored
    async with AsyncSessionLocal() as db:
        evs = (await db.execute(select(ClickEvent).where(ClickEvent.short_code == code))).scalars().all()
        assert len(evs) == 2
        assert all(ev.ip_address is None and ev.ip_hash is not None for ev in evs)

    ts = await client.get(f"/api/analytics/timeseries?short_code={code}&granularity=hour", headers=hdrs)
    assert ts.status_code == 200 and sum(p["clicks"] for p in ts.json()) == 2

    bd = await client.get(f"/api/analytics/breakdown?short_code={code}", headers=hdrs)
    assert bd.status_code == 200 and bd.json()["total_events"] == 2
    assert {b["value"] for b in bd.json()["devices"]} == {"desktop", "mobile"}

    exp = await client.get("/api/analytics/export", headers=hdrs)
    assert exp.status_code == 200 and "'=CMD('evil')" in exp.text


async def test_abuse_reporting_blocklist_and_admin_rbac(client: httpx.AsyncClient):
    user_hdrs = await register_and_auth(client, "member@example.com")
    admin_hdrs = await register_and_auth(client, "admin@example.com")
    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == "admin@example.com").values(role="admin"))
        await db.commit()
    invalidate_user_cache("admin@example.com")

    # Create link and report it publicly
    lr = await client.post("/api/links", json={"url": "https://phish.example/login"}, headers=user_hdrs)
    code = lr.json()["short_code"]
    rep = await client.post("/api/abuse/reports", json={"short_code": code, "reason": "Suspicious phishing page"})
    assert rep.status_code == 201
    rep_id = rep.json()["id"]

    # Normal user forbidden from admin endpoints
    assert (await client.get("/api/admin/abuse/reports", headers=user_hdrs)).status_code == 403

    # Admin resolves report & deactivates link
    res = await client.patch(
        f"/api/admin/abuse/reports/{rep_id}",
        json={"status": "actioned", "deactivate_link": True},
        headers=admin_hdrs,
    )
    assert res.status_code == 200
    assert (await client.get(f"/{code}")).status_code == 404

    # Blocklist blocks new links to domain
    bl = await client.post(
        "/api/admin/blocklist",
        json={"domain": "blocked.example", "reason": "Malware host"},
        headers=admin_hdrs,
    )
    assert bl.status_code == 201
    denied = await client.post("/api/links", json={"url": "https://blocked.example/payload"}, headers=user_hdrs)
    assert denied.status_code == 403

    logs = await client.get("/api/admin/audit-logs", headers=admin_hdrs)
    assert logs.status_code == 200 and len(logs.json()) >= 2
