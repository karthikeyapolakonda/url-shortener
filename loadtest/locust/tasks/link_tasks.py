"""Controlled link CRUD and bounded bulk tasks strictly scoped to test-owned links."""

from __future__ import annotations

import secrets
from typing import Any

from ..config import LoadTestConfig
from ..test_data.fixtures import TestFixtures


def _auth_headers(bearer_token: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}


def list_links(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    with client.get(
        "/api/links?limit=20&include_total=false",
        headers=_auth_headers(bearer_token),
        name="GET /api/links",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def get_link_stats(client: Any, cfg: LoadTestConfig, fixtures: TestFixtures, bearer_token: str) -> None:
    code = fixtures.pick_owned_created_code() or fixtures.pick_redirect_code(cfg.hot_code_probability)
    if not code:
        list_links(client, cfg, bearer_token)
        return
    with client.get(
        f"/api/links/{code}",
        headers=_auth_headers(bearer_token),
        name="GET /api/links/{short_code}",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        elif resp.status_code == 404 and fixtures.pick_owned_created_code() is None:
            # Fixture code may belong to another user; don't inflate 5xx/server errors
            resp.failure("404: fixture code not owned by test account")
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def create_link(client: Any, cfg: LoadTestConfig, fixtures: TestFixtures, bearer_token: str) -> str | None:
    if not fixtures.try_reserve_create_slot(cfg.max_created_links_per_run, 1):
        # Write cap reached — fall back cleanly to read-only list to avoid unbounded DB growth
        list_links(client, cfg, bearer_token)
        return None
    nonce = secrets.token_hex(6)
    target = f"{cfg.expected_location_prefix or 'https://example.com/loadtest/'}{nonce}"
    with client.post(
        "/api/links",
        json={"url": target, "tags": "locust,test-owned"},
        headers=_auth_headers(bearer_token),
        name="POST /api/links",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 201:
            code = str(resp.json().get("short_code", ""))
            if code:
                fixtures.record_created_codes([code])
            resp.success()
            return code or None
        fixtures.release_create_slot(1)
        resp.failure(f"expected 201, got {resp.status_code}")
        return None


def update_owned_link(client: Any, cfg: LoadTestConfig, fixtures: TestFixtures, bearer_token: str) -> None:
    code = fixtures.pick_owned_created_code()
    if not code:
        list_links(client, cfg, bearer_token)
        return
    nonce = secrets.token_hex(4)
    with client.patch(
        f"/api/links/{code}",
        json={"title": f"lt-{nonce}"},
        headers=_auth_headers(bearer_token),
        name="PATCH /api/links/{short_code}",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def bulk_create_owned_links(client: Any, cfg: LoadTestConfig, fixtures: TestFixtures, bearer_token: str) -> None:
    batch_size = min(100, max(1, cfg.bulk_batch_size))
    if not fixtures.try_reserve_create_slot(cfg.max_created_links_per_run, batch_size):
        update_owned_link(client, cfg, fixtures, bearer_token)
        return
    prefix = cfg.expected_location_prefix or "https://example.com/loadtest/"
    items = [{"url": f"{prefix}bulk/{secrets.token_hex(5)}", "tags": "locust,bulk"} for _ in range(batch_size)]
    with client.post(
        "/api/links/bulk",
        json={"items": items},
        headers=_auth_headers(bearer_token),
        name="POST /api/links/bulk",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 201:
            created_items = resp.json().get("items") or []
            codes = [str(it.get("short_code", "")) for it in created_items if it.get("short_code")]
            fixtures.record_created_codes(codes)
            resp.success()
        else:
            fixtures.release_create_slot(batch_size)
            resp.failure(f"expected 201, got {resp.status_code}")
