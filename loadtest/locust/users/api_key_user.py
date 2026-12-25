"""API-key virtual user separating expected 401/403/429 rejections from real failures."""

from __future__ import annotations

import secrets

from locust import HttpUser, between, task

from ..config import LoadTestConfig
from ..test_data.fixtures import TestFixtures


class APIKeyUser(HttpUser):
    abstract = True
    wait_time = between(0.5, 2.0)

    def _ctx(self) -> tuple[LoadTestConfig, TestFixtures]:
        return self.environment.loadtest_config, self.environment.loadtest_fixtures  # type: ignore[attr-defined]

    @task(4)
    def read_with_read_key(self) -> None:
        cfg, _ = self._ctx()
        if not cfg.api_key_read:
            return
        with self.client.get(
            "/api/links?limit=10&include_total=false",
            headers={"X-API-Key": cfg.api_key_read},
            name="GET /api/links [api-key:read]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"expected 200, got {resp.status_code}")

    @task(2)
    def write_denied_for_read_key(self) -> None:
        """Expected 403 scope rejection logged under its own metric name."""
        cfg, _ = self._ctx()
        if not cfg.api_key_read:
            return
        with self.client.post(
            "/api/links",
            json={"url": "https://example.com/should-be-403"},
            headers={"X-API-Key": cfg.api_key_read},
            name="POST /api/links [expected-403-scope]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 403:
                resp.success()
            else:
                resp.failure(f"expected 403 scope denial, got {resp.status_code}")

    @task(2)
    def write_with_write_key(self) -> None:
        cfg, fixtures = self._ctx()
        if not cfg.api_key_write or not fixtures.try_reserve_create_slot(cfg.max_created_links_per_run, 1):
            return
        nonce = secrets.token_hex(5)
        with self.client.post(
            "/api/links",
            json={"url": f"https://example.com/loadtest/ak/{nonce}", "tags": "locust,apikey"},
            headers={"X-API-Key": cfg.api_key_write},
            name="POST /api/links [api-key:write]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 201:
                code = str(resp.json().get("short_code", ""))
                if code:
                    fixtures.record_created_codes([code])
                resp.success()
            else:
                fixtures.release_create_slot(1)
                resp.failure(f"expected 201, got {resp.status_code}")

    @task(1)
    def limited_key_expects_200_or_429(self) -> None:
        """Expected per-key rate-limit enforcement tracked separately from server errors."""
        cfg, _ = self._ctx()
        if not cfg.api_key_limited:
            return
        with self.client.get(
            "/api/links?limit=5&include_total=false",
            headers={"X-API-Key": cfg.api_key_limited},
            name="GET /api/links [expected-200-or-429-key-limit]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code in (200, 429):
                resp.success()
            else:
                resp.failure(f"expected 200 or 429, got {resp.status_code}")

    @task(1)
    def invalid_key_expects_401(self) -> None:
        """Expected auth rejection tracked separately from unexpected failures."""
        cfg, _ = self._ctx()
        with self.client.get(
            "/api/auth/me",
            headers={"X-API-Key": cfg.api_key_invalid},
            name="GET /api/auth/me [expected-401-bad-key]",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 401:
                resp.success()
            else:
                resp.failure(f"expected 401, got {resp.status_code}")
