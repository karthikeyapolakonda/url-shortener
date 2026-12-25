"""Threshold evaluator, HTTP status collector, and automatic stop watchdog."""

from __future__ import annotations

import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ThresholdConfig


@dataclass
class RunTelemetry:
    """Thread-safe runtime metrics captured across Locust request callbacks."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    total_requests: int = 0
    failed_requests: int = 0
    http_5xx_count: int = 0
    connection_errors: int = 0
    status_counts: Counter[str] = field(default_factory=Counter)
    error_messages: Counter[str] = field(default_factory=Counter)
    ops_snapshots: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str = ""
    stop_triggered: bool = False

    def record_request(
        self,
        *,
        status_code: int | None,
        exception: BaseException | None,
        is_connection_error: bool = False,
    ) -> None:
        with self.lock:
            self.total_requests += 1
            if status_code and status_code > 0:
                self.status_counts[str(status_code)] += 1
                if status_code >= 500:
                    self.http_5xx_count += 1
            else:
                self.status_counts["CONN_ERROR"] += 1
            if exception is not None:
                self.failed_requests += 1
                msg = f"{type(exception).__name__}: {str(exception)[:120]}"
                self.error_messages[msg] += 1
                if is_connection_error or not status_code:
                    self.connection_errors += 1

    def take_delta(self) -> dict[str, Any]:
        """Atomically extract accumulated delta counters for worker-to-master shipping."""
        with self.lock:
            delta: dict[str, Any] = {
                "total_requests": self.total_requests,
                "failed_requests": self.failed_requests,
                "http_5xx_count": self.http_5xx_count,
                "connection_errors": self.connection_errors,
                "status_counts": dict(self.status_counts),
                "error_messages": dict(self.error_messages),
            }
            self.total_requests = 0
            self.failed_requests = 0
            self.http_5xx_count = 0
            self.connection_errors = 0
            self.status_counts.clear()
            self.error_messages.clear()
            return delta

    def merge_delta(self, delta: dict[str, Any]) -> None:
        """Merge a worker telemetry delta into master's authoritative RunTelemetry."""
        if not delta:
            return
        with self.lock:
            self.total_requests += int(delta.get("total_requests", 0) or 0)
            self.failed_requests += int(delta.get("failed_requests", 0) or 0)
            self.http_5xx_count += int(delta.get("http_5xx_count", 0) or 0)
            self.connection_errors += int(delta.get("connection_errors", 0) or 0)
            for k, v in (delta.get("status_counts") or {}).items():
                self.status_counts[str(k)] += int(v)
            for k, v in (delta.get("error_messages") or {}).items():
                self.error_messages[str(k)] += int(v)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            fail_rate = (self.failed_requests / self.total_requests * 100.0) if self.total_requests else 0.0
            return {
                "total_requests": self.total_requests,
                "failed_requests": self.failed_requests,
                "failure_rate_pct": round(fail_rate, 3),
                "http_5xx_count": self.http_5xx_count,
                "connection_errors": self.connection_errors,
                "status_counts": dict(sorted(self.status_counts.items())),
                "top_errors": dict(self.error_messages.most_common(10)),
                "stop_triggered": self.stop_triggered,
                "stop_reason": self.stop_reason,
                "ops_snapshots": list(self.ops_snapshots),
            }


def check_auto_stop(
    telemetry: RunTelemetry,
    thresholds: ThresholdConfig,
    *,
    current_p95_ms: float | None = None,
    stop_file: str = "",
    fallback_total_requests: int = 0,
    fallback_failed_requests: int = 0,
) -> str | None:
    """Return an auto-stop reason string if any emergency condition is breached."""
    if stop_file and Path(stop_file).exists():
        return f"Explicit stop file detected: {stop_file}"

    snap = telemetry.snapshot()
    total = max(snap["total_requests"], fallback_total_requests)
    failed = max(snap["failed_requests"], fallback_failed_requests)
    fail_rate = (failed / total * 100.0) if total else 0.0
    if snap["http_5xx_count"] >= thresholds.max_5xx_before_stop:
        return f"HTTP 5xx count reached {snap['http_5xx_count']} (limit {thresholds.max_5xx_before_stop})"
    if snap["connection_errors"] >= thresholds.max_conn_errors_before_stop:
        return (
            f"Connection/timeout errors reached {snap['connection_errors']} "
            f"(limit {thresholds.max_conn_errors_before_stop})"
        )
    if total >= thresholds.min_requests_before_stop:
        if fail_rate > thresholds.auto_stop_failure_rate_pct:
            return (
                f"Failure rate {fail_rate:.2f}% exceeded auto-stop threshold "
                f"{thresholds.auto_stop_failure_rate_pct:.2f}%"
            )
        if current_p95_ms is not None and current_p95_ms > thresholds.emergency_p95_ms:
            return (
                f"p95 latency {current_p95_ms:.1f} ms exceeded emergency threshold "
                f"{thresholds.emergency_p95_ms:.1f} ms"
            )
    return None


def evaluate_verdict(
    *,
    total_requests: int,
    failure_rate_pct: float,
    redirect_p95_ms: float | None,
    redirect_p99_ms: float | None,
    http_5xx_count: int,
    connection_errors: int,
    stop_triggered: bool,
    thresholds: ThresholdConfig,
    early_exit: bool = False,
) -> tuple[str, list[str]]:
    """Compute final verdict ('PASS', 'WARNING', or 'FAIL') and violation list."""
    violations: list[str] = []
    warnings: list[str] = []

    if total_requests == 0:
        return "FAIL", ["Zero requests were executed."]
    if stop_triggered:
        violations.append("Run terminated early by automatic safety stop condition.")
    elif early_exit:
        violations.append("Run terminated early before completing the configured stage duration.")
    if failure_rate_pct > thresholds.auto_stop_failure_rate_pct:
        violations.append(
            f"Failure rate {failure_rate_pct:.2f}% > auto-stop {thresholds.auto_stop_failure_rate_pct:.2f}%."
        )
    elif failure_rate_pct > thresholds.max_failure_rate_pct:
        warnings.append(
            f"Failure rate {failure_rate_pct:.2f}% > target {thresholds.max_failure_rate_pct:.2f}%."
        )
    if redirect_p95_ms is not None and redirect_p95_ms > thresholds.max_p95_redirect_ms:
        warnings.append(
            f"Redirect p95 {redirect_p95_ms:.1f} ms > target {thresholds.max_p95_redirect_ms:.1f} ms."
        )
    if redirect_p99_ms is not None and redirect_p99_ms > thresholds.max_p99_redirect_ms:
        warnings.append(
            f"Redirect p99 {redirect_p99_ms:.1f} ms > target {thresholds.max_p99_redirect_ms:.1f} ms."
        )
    if http_5xx_count > 0:
        warnings.append(f"Observed {http_5xx_count} HTTP 5xx responses (target: 0).")
    if connection_errors > 0:
        warnings.append(f"Observed {connection_errors} connection/timeout errors (target: 0).")

    if violations:
        return "FAIL", violations + warnings
    if warnings:
        return "WARNING", warnings
    return "PASS", []


def start_watchdog_thread(
    *,
    environment: Any,
    telemetry: RunTelemetry,
    thresholds: ThresholdConfig,
    stop_event: threading.Event,
    host: str,
    collect_ops_stats: bool,
    ops_stats_interval_seconds: float,
    stop_file: str,
) -> threading.Thread:
    """Background daemon polling stop conditions and optional `/api/ops/stats`."""

    def _run() -> None:
        last_ops_poll = 0.0
        while not stop_event.is_set():
            current_p95: float | None = None
            fb_total = 0
            fb_failed = 0
            try:
                stats_total = environment.stats.total
                fb_total = int(stats_total.num_requests)
                fb_failed = int(stats_total.num_failures)
                if stats_total.num_requests >= thresholds.min_requests_before_stop:
                    current_p95 = float(stats_total.get_response_time_percentile(0.95) or 0.0)
            except Exception:
                current_p95 = None

            reason = check_auto_stop(
                telemetry,
                thresholds,
                current_p95_ms=current_p95,
                stop_file=stop_file,
                fallback_total_requests=fb_total,
                fallback_failed_requests=fb_failed,
            )
            if reason and not telemetry.stop_triggered:
                with telemetry.lock:
                    telemetry.stop_triggered = True
                    telemetry.stop_reason = reason
                runner = getattr(environment, "runner", None)
                # Defense-in-depth: never let a WorkerRunner unilaterally abort a distributed run.
                if runner is not None and type(runner).__name__ != "WorkerRunner":
                    runner.quit()
                return

            now = time.monotonic()
            if collect_ops_stats and (now - last_ops_poll) >= ops_stats_interval_seconds:
                last_ops_poll = now
                try:
                    import httpx

                    with httpx.Client(base_url=host, timeout=3.0) as client:
                        resp = client.get("/api/ops/stats")
                        if resp.status_code == 200:
                            data = resp.json()
                            with telemetry.lock:
                                telemetry.ops_snapshots.append(
                                    {
                                        "ts": round(time.time(), 1),
                                        "database_pool": data.get("database_pool"),
                                        "database_queries": data.get("database_queries"),
                                        "redis_cache": data.get("redis_cache"),
                                        "redis_streams": data.get("redis_streams"),
                                        "analytics": {
                                            "backend": data.get("analytics", {}).get("backend"),
                                            "queue_depth": data.get("analytics", {}).get("queue_depth"),
                                            "enqueued_total": data.get("analytics", {}).get("enqueued_total"),
                                            "flushed_total": data.get("analytics", {}).get("flushed_total"),
                                            "rejected_total": data.get("analytics", {}).get("rejected_total"),
                                            "dead_lettered_total": data.get("analytics", {}).get("dead_lettered_total"),
                                        },
                                        "cache_l1_entries": data.get("cache", {}).get("l1", {}).get("entries"),
                                        "cache_l1_hit_rate": data.get("cache", {}).get("l1", {}).get("hit_rate"),
                                    }
                                )
                except Exception:
                    # Telemetry polling must never destabilize or fail the load test itself.
                    pass

            stop_event.wait(timeout=2.0)

    thread = threading.Thread(target=_run, name="locust-safety-watchdog", daemon=True)
    thread.start()
    return thread
