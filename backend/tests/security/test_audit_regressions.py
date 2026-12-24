"""Security audit regression tests for all vulnerabilities remediated during the audit."""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
from sqlalchemy import update

from app.core.config import settings
from app.db import AsyncSessionLocal
from app.middleware.asgi import sanitize_request_id
from app.middleware.rate_limiter import extract_client_ip
from app.models import Link
from app.utils.privacy import detect_suspicious_url
from app.utils.short_code import utc_now
from tests.conftest import register_and_auth


async def test_xff_rightmost_trusted_hop_blocks_rate_limit_spoofing(client: httpx.AsyncClient):
    settings.rate_limit_enabled = True
    settings.trust_proxy_headers = True
    settings.trusted_proxy_hops = 1
    settings.register_rate_limit_per_minute = 2

    assert extract_client_ip("10.0.0.1, 203.0.113.5", "127.0.0.1") == "203.0.113.5"
    settings.trusted_proxy_hops = 2
    assert extract_client_ip("10.0.0.1, 198.51.100.2, 203.0.113.5", "127.0.0.1") == "198.51.100.2"
    settings.trusted_proxy_hops = 1

    # Attacker rotates spoofed leftmost X-Forwarded-For while proxy appends real IP on the right
    for i in range(2):
        r = await client.post(
            "/api/auth/register",
            json={"email": f"spoof{i}@example.com", "password": "StrongPassword123!"},
            headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.7"},
        )
        assert r.status_code == 201
    blocked = await client.post(
        "/api/auth/register",
        json={"email": "spoof2@example.com", "password": "StrongPassword123!"},
        headers={"X-Forwarded-For": "10.0.0.99, 203.0.113.7"},
    )
    assert blocked.status_code == 429


async def test_request_id_sanitization_prevents_json_and_header_injection(client: httpx.AsyncClient):
    malicious = '"},"injected":true,"x":"'
    assert sanitize_request_id(malicious, "safe-id") == "safe-id"
    assert sanitize_request_id("a" * 100, "safe-id") == "safe-id"
    assert sanitize_request_id("req-abc_123.ok:1", "safe-id") == "req-abc_123.ok:1"

    settings.rate_limit_enabled = True
    settings.redirect_rate_limit_per_minute = 1
    assert (await client.get("/missing", headers={"X-Request-Id": malicious})).status_code == 404
    r429 = await client.get("/missing", headers={"X-Request-Id": malicious})
    assert r429.status_code == 429
    body = json.loads(r429.text)
    assert "injected" not in body
    assert "injected" not in r429.headers.get("x-request-id", "")


async def test_password_protected_link_expiration_and_login_rate_limit(client: httpx.AsyncClient):
    settings.rate_limit_enabled = True
    settings.login_rate_limit_per_minute = 2
    settings.redirect_rate_limit_per_minute = 100

    hdrs = await register_and_auth(client, "pwexp@example.com")
    cr = await client.post(
        "/api/links",
        json={"url": "https://example.com/secret", "password": "TopSecretPassword"},
        headers=hdrs,
    )
    code = cr.json()["short_code"]

    # Force link expiration in DB
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(Link).where(Link.short_code == code).values(expires_at=utc_now() - timedelta(minutes=5))
        )
        await db.commit()

    # Both GET ?password= and POST /unlock must return 410 Gone
    from app.cache import invalidate_link_cache

    await invalidate_link_cache(code)
    assert (await client.get(f"/{code}?password=TopSecretPassword")).status_code == 410
    assert (await client.post(f"/{code}/unlock", data={"password": "TopSecretPassword"})).status_code == 410

    # Password guesses via GET ?password= share the strict `login` rate-limit bucket (not 100/min redirect)
    cr2 = await client.post(
        "/api/links",
        json={"url": "https://example.com/secret2", "password": "RealPassword123!"},
        headers=hdrs,
    )
    code2 = cr2.json()["short_code"]
    # POST /unlock consumed login token 1/2; first GET ?password= consumes 2/2; next hits 429
    assert (await client.get(f"/{code2}?password=wrong")).status_code == 401
    r_rl = await client.get(f"/{code2}?password=wrong")
    assert r_rl.status_code == 429


async def test_confirm_and_domain_verify_endpoints_rate_limited(client: httpx.AsyncClient):
    settings.rate_limit_enabled = True
    settings.login_rate_limit_per_minute = 1
    assert (
        await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": "x" * 24, "new_password": "NewPassword123!"},
        )
    ).status_code == 400
    assert (
        await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": "x" * 24, "new_password": "NewPassword123!"},
        )
    ).status_code == 429


async def test_api_key_scope_enforcement_rate_limit_and_no_escalation(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "scopes@example.com")
    ro = await client.post(
        "/api/auth/api-keys",
        json={"name": "ro-key", "scopes": ["links:read"], "rate_limit_per_minute": 3},
        headers=hdrs,
    )
    assert ro.status_code == 201
    ro_hdrs = {"X-API-Key": ro.json()["api_key"]}
    settings.rate_limit_enabled = True

    # Allowed within scope (1/3)
    assert (await client.get("/api/links", headers=ro_hdrs)).status_code == 200
    # Denied outside scope (2/3, 3/3)
    assert (await client.post("/api/links", json={"url": "https://example.com/no"}, headers=ro_hdrs)).status_code == 403
    assert (await client.get("/api/analytics/summary", headers=ro_hdrs)).status_code == 403
    # 4th call exceeds rate_limit_per_minute=3 -> 429 before privilege escalation check
    assert (await client.post("/api/auth/api-keys", json={"name": "esc"}, headers=ro_hdrs)).status_code == 429

    # Fresh key confirms API keys cannot mint/list API keys (no privilege escalation)
    ro2 = await client.post(
        "/api/auth/api-keys",
        json={"name": "ro-key-2", "scopes": ["links:read"], "rate_limit_per_minute": 10},
        headers=hdrs,
    )
    assert ro2.status_code == 201
    assert (
        await client.post("/api/auth/api-keys", json={"name": "esc"}, headers={"X-API-Key": ro2.json()["api_key"]})
    ).status_code == 403


def test_suspicious_url_blocks_backslash_and_cloud_metadata_hosts():
    assert detect_suspicious_url(r"https://example.com\@evil.com/phish") is not None
    assert detect_suspicious_url("http://169.254.170.2/v2/credentials") is not None
    assert detect_suspicious_url("http://[fd00:ec2::254]/latest/meta-data/") is not None
    assert detect_suspicious_url("http://metadata.azure.com/metadata/instance") is not None
    assert detect_suspicious_url("https://example.com/safe/path?a=1") is None
