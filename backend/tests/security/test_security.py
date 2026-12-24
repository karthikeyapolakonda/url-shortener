"""Security regression suite: IDOR, RBAC, token confusion, SSRF/unsafe schemes, CSV, headers."""

from __future__ import annotations

import httpx

from app.core.config import settings
from app.core.security import create_refresh_token
from app.utils.privacy import sanitize_csv_cell
from tests.conftest import register_and_auth


async def test_idor_cross_user_isolation(client: httpx.AsyncClient):
    alice = await register_and_auth(client, "alice@example.com")
    bob = await register_and_auth(client, "bob@example.com")

    lr = await client.post("/api/links", json={"url": "https://example.com/alice-private"}, headers=alice)
    code = lr.json()["short_code"]
    assert (await client.get(f"/api/links/{code}", headers=bob)).status_code == 404
    assert (await client.patch(f"/api/links/{code}", json={"title": "pwn"}, headers=bob)).status_code == 404
    assert (await client.delete(f"/api/links/{code}", headers=bob)).status_code == 404

    dom = await client.post("/api/domains", json={"domain": "alice.example.com"}, headers=alice)
    dom_id = dom.json()["id"]
    assert (await client.delete(f"/api/domains/{dom_id}", headers=bob)).status_code == 404

    ak = await client.post("/api/auth/api-keys", json={"name": "alice-key"}, headers=alice)
    assert (await client.delete(f"/api/auth/api-keys/{ak.json()['id']}", headers=bob)).status_code == 404


async def test_refresh_token_cannot_be_used_as_access_token(client: httpx.AsyncClient):
    refresh_tok, _jti, _exp_s, _exp_at = create_refresh_token("user@example.com", user_id=1)
    resp = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {refresh_tok}"})
    assert resp.status_code == 401


async def test_unsafe_url_schemes_and_userinfo_phishing_blocked(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "urls@example.com")
    for bad in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "https://bank.com@evil.example/login",
    ):
        resp = await client.post("/api/links", json={"url": bad}, headers=hdrs)
        assert resp.status_code == 422, f"Expected 422 for {bad}, got {resp.status_code}"


async def test_oversized_body_rejected_with_413(client: httpx.AsyncClient):
    settings.max_request_body_bytes = 2048
    big = "x" * 4096
    resp = await client.post(
        "/api/auth/register",
        content=f'{{"email":"a@b.com","password":"{big}"}}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413


async def test_security_headers_and_correlation_id(client: httpx.AsyncClient):
    resp = await client.get("/health/live", headers={"X-Correlation-ID": "corr-xyz-99"})
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-correlation-id"] == "corr-xyz-99"
    assert "x-request-id" in resp.headers


def test_csv_formula_injection_sanitized():
    assert sanitize_csv_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_csv_cell("+1+1") == "'+1+1"
    assert sanitize_csv_cell("@cmd") == "'@cmd"
    assert sanitize_csv_cell("safe value") == "safe value"
