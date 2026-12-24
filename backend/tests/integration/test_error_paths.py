"""Meaningful integration tests for error branches, QR cache hits, and edge validations."""

from __future__ import annotations

import httpx

from app.core.config import settings
from app.services.analytics_service import analytics_buffer
from app.services.qr_service import render_qr_code
from tests.conftest import register_and_auth


async def test_qr_cache_hit_and_size_clamping():
    b1, mt1 = render_qr_code("http://localhost:8000/abc1234", fmt="svg", size=256)
    b2, mt2 = render_qr_code("http://localhost:8000/abc1234", fmt="svg", size=256)
    assert b1 == b2 and mt1 == mt2 == "image/svg+xml"
    b3, mt3 = render_qr_code("http://localhost:8000/abc1234", fmt="png", size=50)
    assert b3.startswith(b"\x89PNG") and mt3 == "image/png"


async def test_auth_error_branches_and_api_key_404s(client: httpx.AsyncClient):
    # Duplicate register
    hdrs = await register_and_auth(client, "dup@example.com")
    assert (
        await client.post("/api/auth/register", json={"email": "dup@example.com", "password": "StrongPassword123!"})
    ).status_code == 409

    # Bad login & bad refresh
    bad_login = await client.post("/api/auth/login", data={"username": "dup@example.com", "password": "wrong1234"})
    assert bad_login.status_code == 401
    bad_ref = await client.post("/api/auth/refresh", json={"refresh_token": "invalid-refresh-token-value"})
    assert bad_ref.status_code == 401

    # Invalid reset & verification tokens
    assert (
        await client.post(
            "/api/auth/password-reset/confirm",
            json={"token": "x" * 24, "new_password": "NewStrongPassword456!"},
        )
    ).status_code == 400
    assert (await client.post("/api/auth/verify-email/confirm", json={"token": "y" * 24})).status_code == 400

    # Nonexistent API key rotate/revoke & bad X-API-Key header
    assert (await client.post("/api/auth/api-keys/9999/rotate", headers=hdrs)).status_code == 404
    assert (await client.delete("/api/auth/api-keys/9999", headers=hdrs)).status_code == 404
    assert (await client.get("/api/auth/me", headers={"X-API-Key": "stb_bad_key"})).status_code == 401


async def test_links_and_domains_error_branches(client: httpx.AsyncClient):
    hdrs = await register_and_auth(client, "errs@example.com")
    # Duplicate custom code -> 409
    assert (
        await client.post("/api/links", json={"url": "https://example.com/1", "custom_code": "taken99"}, headers=hdrs)
    ).status_code == 201
    assert (
        await client.post("/api/links", json={"url": "https://example.com/2", "custom_code": "taken99"}, headers=hdrs)
    ).status_code == 409
    # Bulk duplicate custom codes -> 409
    assert (
        await client.post(
            "/api/links/bulk",
            json={
                "items": [
                    {"url": "https://example.com/a", "custom_code": "bdup01"},
                    {"url": "https://example.com/b", "custom_code": "bdup01"},
                ]
            },
            headers=hdrs,
        )
    ).status_code == 409
    # Invalid keyset cursor -> 422
    assert (await client.get("/api/links?cursor=not_valid_base64!!!", headers=hdrs)).status_code == 422
    # Missing link stats/qr/patch/delete -> 404
    assert (await client.get("/api/links/missing99", headers=hdrs)).status_code == 404
    assert (await client.get("/api/links/missing99/qr", headers=hdrs)).status_code == 404
    assert (await client.patch("/api/links/missing99", json={"title": "x"}, headers=hdrs)).status_code == 404
    assert (await client.delete("/api/links/missing99", headers=hdrs)).status_code == 404

    # Duplicate domain -> 409, missing domain verify/delete -> 404
    assert (await client.post("/api/domains", json={"domain": "dup.example.org"}, headers=hdrs)).status_code == 201
    assert (await client.post("/api/domains", json={"domain": "dup.example.org"}, headers=hdrs)).status_code == 409
    assert (await client.post("/api/domains/9999/verify?token=abc", headers=hdrs)).status_code == 404
    assert (await client.delete("/api/domains/9999", headers=hdrs)).status_code == 404


async def test_durable_memory_queue_backpressure_rejection(client: httpx.AsyncClient):
    settings.analytics_backend = "memory"
    settings.analytics_delivery_policy = "durable"
    settings.analytics_queue_max_size = 2
    analytics_buffer.reset_for_tests()
    assert analytics_buffer.enqueue(link_id=1, short_code="a", ip_address=None, user_agent=None, referer=None)
    assert analytics_buffer.enqueue(link_id=1, short_code="b", ip_address=None, user_agent=None, referer=None)
    # 3rd event is explicitly rejected (not silently dropped!)
    assert not analytics_buffer.enqueue(link_id=1, short_code="c", ip_address=None, user_agent=None, referer=None)
    st = analytics_buffer.stats()
    assert st["rejected_total"] == 1 and st["dropped_total"] == 0
    settings.analytics_queue_max_size = 200_000
    analytics_buffer.reset_for_tests()
