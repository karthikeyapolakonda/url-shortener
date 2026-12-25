"""Configurable mixed production-like workload (default: 75/10/8/4/3%)."""

from __future__ import annotations

import random

from locust import HttpUser, between, task

from ..config import LoadTestConfig
from ..tasks.analytics_tasks import read_random_analytics
from ..tasks.auth_tasks import obtain_shared_bearer_token
from ..tasks.link_tasks import bulk_create_owned_links, create_link, list_links, update_owned_link
from ..tasks.redirect_tasks import execute_redirect
from ..test_data.fixtures import TestFixtures


class MixedTrafficUser(HttpUser):
    abstract = True
    wait_time = between(0.5, 2.0)
    _token: str = ""

    def _ctx(self) -> tuple[LoadTestConfig, TestFixtures]:
        return self.environment.loadtest_config, self.environment.loadtest_fixtures  # type: ignore[attr-defined]

    def on_start(self) -> None:
        cfg, _ = self._ctx()
        if cfg.env != "production":
            self._token = obtain_shared_bearer_token(self.client, cfg)

    @task
    def run_weighted_action(self) -> None:
        cfg, fixtures = self._ctx()
        w = cfg.mixed_weights
        buckets = (
            ("redirect", w.redirect),
            ("auth_read", w.auth_read),
            ("link_create", w.link_create),
            ("analytics_read", w.analytics_read),
            ("update_or_bulk", w.update_or_bulk),
        )
        total = sum(weight for _, weight in buckets)
        if total <= 0:
            execute_redirect(self.client, cfg, fixtures)
            return
        roll = random.randrange(total)
        acc = 0
        chosen = "redirect"
        for name, weight in buckets:
            acc += weight
            if roll < acc:
                chosen = name
                break

        # If no auth token is configured, gracefully keep traffic read-only redirects.
        if chosen != "redirect" and not self._token:
            execute_redirect(self.client, cfg, fixtures, name_label="GET /{short_code} [mixed-fallback]")
            return

        if chosen == "redirect":
            execute_redirect(self.client, cfg, fixtures, name_label="GET /{short_code} [mixed]")
        elif chosen == "auth_read":
            list_links(self.client, cfg, self._token)
        elif chosen == "link_create":
            create_link(self.client, cfg, fixtures, self._token)
        elif chosen == "analytics_read":
            read_random_analytics(self.client, cfg, self._token)
        else:
            if random.random() < 0.7:
                update_owned_link(self.client, cfg, fixtures, self._token)
            else:
                bulk_create_owned_links(self.client, cfg, fixtures, self._token)
