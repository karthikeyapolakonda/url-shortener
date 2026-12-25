"""Anonymous redirect-only virtual user (safe for production 5-user smoke tests)."""

from __future__ import annotations

from locust import HttpUser, between, task

from ..config import LoadTestConfig
from ..tasks.redirect_tasks import execute_redirect
from ..test_data.fixtures import TestFixtures


class AnonymousRedirectUser(HttpUser):
    abstract = True
    wait_time = between(0.5, 2.0)

    def _ctx(self) -> tuple[LoadTestConfig, TestFixtures]:
        return self.environment.loadtest_config, self.environment.loadtest_fixtures  # type: ignore[attr-defined]

    @task(8)
    def visit_short_link(self) -> None:
        cfg, fixtures = self._ctx()
        execute_redirect(self.client, cfg, fixtures, name_label="GET /{short_code} [anon]")

    @task(1)
    def check_health_live(self) -> None:
        cfg, fixtures = self._ctx()
        if not cfg.anon_include_health:
            execute_redirect(self.client, cfg, fixtures, name_label="GET /{short_code} [anon]")
            return
        with self.client.get(
            "/health/live",
            name="GET /health/live",
            timeout=cfg.request_timeout_seconds,
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"expected 200, got {resp.status_code}")
