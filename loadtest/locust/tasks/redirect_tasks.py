"""Anonymous redirect tasks verifying HTTP 307 + Location without auto-following."""

from __future__ import annotations

from typing import Any

from ..config import LoadTestConfig
from ..test_data.fixtures import TestFixtures


def execute_redirect(
    client: Any,
    cfg: LoadTestConfig,
    fixtures: TestFixtures,
    *,
    name_label: str = "GET /{short_code}",
) -> None:
    """Issue a single redirect check without following Location.

    Verifies HTTP 307 (actual FastAPI temporary redirect contract) and optional
    Location prefix. Falls back to `GET /health/live` only when no fixture codes
    are provided (never invents fake codes that would spam 404s).
    """
    code = fixtures.pick_redirect_code(cfg.hot_code_probability)
    if code is None:
        with client.get(
            "/health/live",
            name="GET /health/live [no-codes-fallback]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"health_live returned {resp.status_code}")
        return

    with client.get(
        f"/{code}",
        name=name_label,
        allow_redirects=False,
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code != 307:
            resp.failure(f"expected 307, got {resp.status_code}")
            return
        location = resp.headers.get("location") or resp.headers.get("Location") or ""
        if not location:
            resp.failure("307 missing Location header")
            return
        if fixtures.expected_location_prefix and not location.startswith(fixtures.expected_location_prefix):
            resp.failure("Location header mismatch against EXPECTED_LOCATION_PREFIX")
            return
        resp.success()
