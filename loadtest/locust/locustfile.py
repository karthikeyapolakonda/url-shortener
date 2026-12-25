"""Production-safe Locust entrypoint for Stub URL Shortener.

Enforces fail-closed environment guardrails before any virtual user spawns,
tracks SLO thresholds with automatic emergency stopping, writes timestamped
CSV/HTML/JSON/Markdown reports with secret redaction, and cleans up ONLY
test-owned links created during the run.
"""

from __future__ import annotations

import csv
import os
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from locust import HttpUser, between, events, task

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from loadtest.locust.config import LoadTestConfig, load_config_from_env  # noqa: E402
from loadtest.locust.environment_guard import validate_environment  # noqa: E402
from loadtest.locust.listeners.reporting import (  # noqa: E402
    build_summary_payload,
    extract_endpoint_stats,
    make_run_report_dir,
    write_reports,
)
from loadtest.locust.listeners.thresholds import RunTelemetry, start_watchdog_thread  # noqa: E402
from loadtest.locust.tasks.analytics_tasks import read_random_analytics  # noqa: E402
from loadtest.locust.tasks.auth_tasks import obtain_shared_bearer_token  # noqa: E402
from loadtest.locust.test_data.fixtures import (  # noqa: E402
    cleanup_test_owned_links,
    load_fixtures,
)
from loadtest.locust.users.anonymous_user import AnonymousRedirectUser  # noqa: E402
from loadtest.locust.users.api_key_user import APIKeyUser  # noqa: E402
from loadtest.locust.users.authenticated_user import AuthenticatedUser  # noqa: E402
from loadtest.locust.users.edge_cases_user import EdgeCaseRedirectUser  # noqa: E402
from loadtest.locust.users.mixed_traffic_user import MixedTrafficUser  # noqa: E402


class AnalyticsReadUser(HttpUser):
    """Read-only analytics dashboard virtual user (never fakes durability from HTTP status)."""

    abstract = True
    wait_time = between(0.5, 2.0)
    _token: str = ""

    def on_start(self) -> None:
        cfg: LoadTestConfig = self.environment.loadtest_config  # type: ignore[attr-defined]
        self._token = obtain_shared_bearer_token(self.client, cfg)

    @task
    def poll_analytics_views(self) -> None:
        cfg: LoadTestConfig = self.environment.loadtest_config  # type: ignore[attr-defined]
        if not self._token:
            return
        read_random_analytics(self.client, cfg, self._token)


# Select concrete user class(es) strictly by LOADTEST_WORKLOAD (default safe: anonymous in prod, mixed elsewhere).
_WORKLOAD_MAP: dict[str, type[HttpUser]] = {
    "anonymous": AnonymousRedirectUser,
    "authenticated": AuthenticatedUser,
    "api_key": APIKeyUser,
    "mixed": MixedTrafficUser,
    "analytics": AnalyticsReadUser,
    "edge_cases": EdgeCaseRedirectUser,
}

_PREVIEW_CFG = load_config_from_env()
_ACTIVE_WORKLOAD = _PREVIEW_CFG.workload if _PREVIEW_CFG.workload in _WORKLOAD_MAP else "anonymous"
_WAIT_MIN = _PREVIEW_CFG.wait_min_seconds
_WAIT_MAX = _PREVIEW_CFG.wait_max_seconds

for _wname, _cls in _WORKLOAD_MAP.items():
    _cls.abstract = _wname != _ACTIVE_WORKLOAD
    if not _cls.abstract:
        _cls.wait_time = between(_WAIT_MIN, _WAIT_MAX)
del _wname, _cls

_RUN_STATE: dict[str, Any] = {
    "cfg": None,
    "fixtures": None,
    "telemetry": RunTelemetry(),
    "stop_event": threading.Event(),
    "watchdog": None,
    "started_at": None,
    "started_mono": 0.0,
    "run_dir": None,
    "user_classes": [],
}


def _write_locust_csv_and_html(environment: Any, run_dir: Path) -> None:
    """Write stats.csv, stats_history.csv, failures.csv, and report.html inside run_dir."""
    stats = getattr(environment, "stats", None)
    if stats is None:
        return
    try:
        from locust.stats import stats_history_to_csv_writer, write_csv_files  # type: ignore[attr-defined]

        _ = stats_history_to_csv_writer
        write_csv_files(stats, str(run_dir / "locust"), full_history=True)
    except Exception:
        # Fallback CSV writer guaranteed across all Locust 2.x releases
        rows = extract_endpoint_stats(environment)
        with (run_dir / "stats.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=[
                    "method",
                    "name",
                    "requests",
                    "failures",
                    "rps",
                    "avg_ms",
                    "median_ms",
                    "p50_ms",
                    "p90_ms",
                    "p95_ms",
                    "p99_ms",
                    "max_ms",
                ],
            )
            writer.writeheader()
            writer.writerows(rows)
        with (run_dir / "failures.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["method", "name", "error", "occurrences"])
            for err in getattr(stats, "errors", {}).values():
                writer.writerow([err.method, err.name, err.error, err.occurrences])
        if not (run_dir / "stats_history.csv").exists():
            (run_dir / "stats_history.csv").write_text(
                "timestamp,user_count,requests_per_second,failures_per_second\n",
                encoding="utf-8",
            )

    try:
        from locust.html import get_html_report

        html_doc = get_html_report(environment, show_download_link=False)
        (run_dir / "report.html").write_text(html_doc, encoding="utf-8")
    except Exception:
        pass


@events.init.add_listener
def _on_init(environment: Any, **_kwargs: Any) -> None:
    opts = getattr(environment, "parsed_options", None)
    host_override = getattr(environment, "host", None) or (getattr(opts, "host", None) if opts else None)
    users_override = getattr(opts, "num_users", None) if opts else None
    spawn_override = getattr(opts, "spawn_rate", None) if opts else None
    runtime_override = getattr(opts, "run_time", None) if opts else None

    cfg = load_config_from_env(
        host_override=host_override,
        users_override=users_override if users_override else None,
        spawn_rate_override=spawn_override if spawn_override else None,
        duration_override=runtime_override if runtime_override else None,
    )
    # Fail closed before any request can be sent.
    validate_environment(cfg)

    fixtures = load_fixtures(cfg)
    environment.loadtest_config = cfg
    environment.loadtest_fixtures = fixtures
    environment.host = cfg.host

    run_dir = make_run_report_dir(cfg.reports_dir, cfg.env, cfg.profile)
    _RUN_STATE["cfg"] = cfg
    _RUN_STATE["fixtures"] = fixtures
    _RUN_STATE["telemetry"] = RunTelemetry()
    _RUN_STATE["stop_event"] = threading.Event()
    _RUN_STATE["run_dir"] = run_dir
    _RUN_STATE["user_classes"] = [cls.__name__ for cls in _WORKLOAD_MAP.values() if not cls.abstract]


@events.test_start.add_listener
def _on_test_start(environment: Any, **_kwargs: Any) -> None:
    cfg: LoadTestConfig | None = _RUN_STATE["cfg"]
    if cfg is None:
        return
    _RUN_STATE["started_at"] = datetime.now(UTC)
    _RUN_STATE["started_mono"] = time.monotonic()
    _RUN_STATE["watchdog"] = start_watchdog_thread(
        environment=environment,
        telemetry=_RUN_STATE["telemetry"],
        thresholds=cfg.thresholds,
        stop_event=_RUN_STATE["stop_event"],
        host=cfg.host,
        collect_ops_stats=cfg.collect_ops_stats,
        ops_stats_interval_seconds=cfg.ops_stats_interval_seconds,
        stop_file=cfg.stop_file,
    )


@events.request.add_listener
def _on_request(
    request_type: str,
    name: str,
    response_time: float,
    response_length: int,
    response: Any = None,
    exception: BaseException | None = None,
    **_kwargs: Any,
) -> None:
    _ = (request_type, name, response_time, response_length)
    telemetry: RunTelemetry = _RUN_STATE["telemetry"]
    status_code: int | None = None
    if response is not None:
        status_code = getattr(response, "status_code", None)
    exc_name = type(exception).__name__.lower() if exception is not None else ""
    is_conn = any(tok in exc_name for tok in ("connection", "timeout", "connect", "socket", "ssl"))
    telemetry.record_request(
        status_code=status_code,
        exception=exception,
        is_connection_error=is_conn,
    )


def _is_worker_runner(environment: Any) -> bool:
    runner = getattr(environment, "runner", None)
    return runner is not None and type(runner).__name__ == "WorkerRunner"


@events.quitting.add_listener
def _on_quitting(environment: Any, **_kwargs: Any) -> None:
    stop_event: threading.Event = _RUN_STATE["stop_event"]
    stop_event.set()
    cfg: LoadTestConfig | None = _RUN_STATE["cfg"]
    fixtures = _RUN_STATE["fixtures"]
    run_dir: Path | None = _RUN_STATE["run_dir"]
    if cfg is None or run_dir is None:
        return
    # In distributed mode, workers never overwrite master reports; master aggregates final stats.
    if _is_worker_runner(environment):
        return

    cleanup_summary = {"requested": 0, "deleted": 0, "failed_batches": 0}
    if cfg.cleanup_created_links and fixtures is not None and cfg.env != "production":
        created = fixtures.snapshot_created_codes()
        token = cfg.test_user_bearer_token or os.environ.get("TEST_USER_BEARER_TOKEN", "")
        if created and token:
            cleanup_summary = cleanup_test_owned_links(
                host=cfg.host,
                bearer_token=token,
                codes=created,
                timeout_seconds=cfg.request_timeout_seconds,
            )

    finished_at = datetime.now(UTC)
    started_at = _RUN_STATE["started_at"] or finished_at
    duration_s = max(0.0, time.monotonic() - _RUN_STATE["started_mono"]) if _RUN_STATE["started_mono"] else 0.0

    # Sync telemetry totals from Locust's aggregated stats when running as MasterRunner
    telemetry: RunTelemetry = _RUN_STATE["telemetry"]
    stats_total = getattr(getattr(environment, "stats", None), "total", None)
    if telemetry.total_requests == 0 and stats_total is not None and stats_total.num_requests > 0:
        with telemetry.lock:
            telemetry.total_requests = int(stats_total.num_requests)
            telemetry.failed_requests = int(stats_total.num_failures)

    _write_locust_csv_and_html(environment, run_dir)
    summary = build_summary_payload(
        cfg=cfg,
        telemetry=telemetry,
        endpoint_rows=extract_endpoint_stats(environment),
        started_at_iso=started_at.isoformat(),
        finished_at_iso=finished_at.isoformat(),
        duration_seconds=duration_s,
        user_classes=list(_RUN_STATE["user_classes"]),
        cleanup_summary=cleanup_summary,
    )
    write_reports(run_dir, summary, secrets=cfg.secret_values())
    if summary["verdict"] == "FAIL":
        environment.process_exit_code = 1
