"""Analytics read tasks against actual implemented dashboard endpoints."""

from __future__ import annotations

import random
from typing import Any

from ..config import LoadTestConfig


def _hdrs(bearer_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {bearer_token}"}


def read_analytics_summary(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    with client.get(
        "/api/analytics/summary?top_limit=5",
        headers=_hdrs(bearer_token),
        name="GET /api/analytics/summary",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def read_analytics_popular(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    with client.get(
        "/api/analytics/popular?limit=10",
        headers=_hdrs(bearer_token),
        name="GET /api/analytics/popular",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def read_analytics_timeseries(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    with client.get(
        "/api/analytics/timeseries?granularity=hour",
        headers=_hdrs(bearer_token),
        name="GET /api/analytics/timeseries",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def read_analytics_breakdown(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    with client.get(
        "/api/analytics/breakdown?limit=10",
        headers=_hdrs(bearer_token),
        name="GET /api/analytics/breakdown",
        timeout=cfg.request_timeout_seconds,
        catch_response=True,
    ) as resp:
        if resp.status_code == 200:
            resp.success()
        else:
            resp.failure(f"expected 200, got {resp.status_code}")


def read_random_analytics(client: Any, cfg: LoadTestConfig, bearer_token: str) -> None:
    fn = random.choice(
        (read_analytics_summary, read_analytics_popular, read_analytics_timeseries, read_analytics_breakdown)
    )
    fn(client, cfg, bearer_token)
