"""Edge-case redirect virtual user covering expired (410), invalid (404), and cold (307) paths."""

from __future__ import annotations

import secrets

from locust import HttpUser, between, task

from ..config import LoadTestConfig
from ..test_data.fixtures import TestFixtures


class EdgeCaseRedirectUser(HttpUser):
    """Tests cache-negative hits (404), expiration handling (410), and cold-key reads (307)."""

    abstract = True
    wait_time = between(0.1, 0.5)

    def _ctx(self) -> tuple[LoadTestConfig, TestFixtures]:
        return self.environment.loadtest_config, self.environment.loadtest_fixtures  # type: ignore[attr-defined]

    @task(4)
    def visit_missing_code_expects_404(self) -> None:
        cfg, _ = self._ctx()
        missing = f"zzmiss{secrets.token_hex(3)}"
        with self.client.get(
            f"/{missing}",
            name="GET /{missing_code} [expected-404]",
            allow_redirects=False,
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 404:
                resp.success()
            else:
                resp.failure(f"expected 404, got {resp.status_code}")

    @task(3)
    def visit_expired_code_expects_410(self) -> None:
        cfg, fixtures = self._ctx()
        code = fixtures.pick_expired_code()
        if not code:
            return
        with self.client.get(
            f"/{code}",
            name="GET /{expired_code} [expected-410]",
            allow_redirects=False,
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 410:
                resp.success()
            else:
                resp.failure(f"expected 410, got {resp.status_code}")

    @task(3)
    def visit_cold_sample_expects_307(self) -> None:
        cfg, fixtures = self._ctx()
        if not fixtures.less_frequent_codes:
            return
        code = fixtures.pick_redirect_code(0.0)
        if not code:
            return
        with self.client.get(
            f"/{code}",
            name="GET /{cold_code} [307]",
            allow_redirects=False,
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 307 and resp.headers.get("location"):
                resp.success()
            else:
                resp.failure(f"expected 307+Location, got {resp.status_code}")
