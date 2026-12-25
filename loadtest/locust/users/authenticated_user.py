"""Authenticated JWT virtual user exercising CRUD, analytics, and bounded bulk writes."""

from __future__ import annotations

from locust import HttpUser, between, task

from ..config import LoadTestConfig
from ..tasks.analytics_tasks import read_random_analytics
from ..tasks.auth_tasks import get_current_user_me, obtain_shared_bearer_token
from ..tasks.link_tasks import (
    bulk_create_owned_links,
    create_link,
    get_link_stats,
    list_links,
    update_owned_link,
)
from ..test_data.fixtures import TestFixtures


class AuthenticatedUser(HttpUser):
    abstract = True
    wait_time = between(0.5, 2.0)
    _token: str = ""

    def _ctx(self) -> tuple[LoadTestConfig, TestFixtures]:
        return self.environment.loadtest_config, self.environment.loadtest_fixtures  # type: ignore[attr-defined]

    def on_start(self) -> None:
        cfg, _ = self._ctx()
        self._token = obtain_shared_bearer_token(self.client, cfg)

    @task(4)
    def read_links_list(self) -> None:
        cfg, _ = self._ctx()
        if self._token:
            list_links(self.client, cfg, self._token)

    @task(2)
    def read_me(self) -> None:
        cfg, _ = self._ctx()
        if self._token:
            get_current_user_me(self.client, cfg, self._token)

    @task(2)
    def read_single_link(self) -> None:
        cfg, fixtures = self._ctx()
        if self._token:
            get_link_stats(self.client, cfg, fixtures, self._token)

    @task(3)
    def create_short_link(self) -> None:
        cfg, fixtures = self._ctx()
        if self._token:
            create_link(self.client, cfg, fixtures, self._token)

    @task(2)
    def read_analytics(self) -> None:
        cfg, _ = self._ctx()
        if self._token:
            read_random_analytics(self.client, cfg, self._token)

    @task(1)
    def update_link(self) -> None:
        cfg, fixtures = self._ctx()
        if self._token:
            update_owned_link(self.client, cfg, fixtures, self._token)

    @task(1)
    def bulk_create(self) -> None:
        cfg, fixtures = self._ctx()
        if self._token:
            bulk_create_owned_links(self.client, cfg, fixtures, self._token)
