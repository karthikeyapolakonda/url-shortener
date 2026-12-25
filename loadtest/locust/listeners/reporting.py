"""Report generator producing timestamped CSV/HTML/JSON/Markdown artifacts with secret redaction."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import LoadTestConfig
from .thresholds import RunTelemetry, evaluate_verdict

_CRED_URL_RE = re.compile(r"((?:rediss?|postgresql(?:\+asyncpg)?|postgres)://[^:\s/]+:)([^@\s/]+)(@)")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I)
_API_KEY_RE = re.compile(r"\bstb_[A-Za-z0-9_\-]{8,}\b")


def redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Scrub Bearer JWTs, API keys, DB/Redis DSN passwords, and known env secrets."""
    cleaned = _CRED_URL_RE.sub(r"\1***REDACTED***\3", text)
    cleaned = _BEARER_RE.sub(r"\1***REDACTED***", cleaned)
    cleaned = _API_KEY_RE.sub("stb_***REDACTED***", cleaned)
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            cleaned = cleaned.replace(secret, "***REDACTED***")
    return cleaned


def make_run_report_dir(base_dir: Path, env: str, profile: str, *, now: datetime | None = None) -> Path:
    ts = (now or datetime.now(UTC)).strftime("%Y-%m-%d_%H%M%S")
    safe_env = re.sub(r"[^a-z0-9_-]", "", env.lower()) or "local"
    safe_profile = re.sub(r"[^a-z0-9_-]", "", profile.lower()) or "run"
    run_dir = base_dir / f"{ts}_{safe_env}_{safe_profile}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def extract_endpoint_stats(environment: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    entries = getattr(getattr(environment, "stats", None), "entries", {}) or {}
    for (_name, _method), entry in sorted(entries.items()):
        rows.append(
            {
                "method": entry.method,
                "name": entry.name,
                "requests": int(entry.num_requests),
                "failures": int(entry.num_failures),
                "rps": round(float(entry.total_rps), 2),
                "avg_ms": round(float(entry.avg_response_time), 2),
                "median_ms": round(float(entry.median_response_time or 0.0), 2),
                "p50_ms": round(float(entry.get_response_time_percentile(0.50) or 0.0), 2),
                "p90_ms": round(float(entry.get_response_time_percentile(0.90) or 0.0), 2),
                "p95_ms": round(float(entry.get_response_time_percentile(0.95) or 0.0), 2),
                "p99_ms": round(float(entry.get_response_time_percentile(0.99) or 0.0), 2),
                "max_ms": round(float(entry.max_response_time or 0.0), 2),
            }
        )
    return rows


_SELF_PROC: Any = None
try:
    import os as _os

    import psutil as _psutil

    _SELF_PROC = _psutil.Process(_os.getpid())
    _SELF_PROC.cpu_percent(interval=None)
except Exception:
    _SELF_PROC = None


def _sample_local_generator_metrics() -> tuple[float | str, float | str]:
    if _SELF_PROC is None:
        return "NOT AVAILABLE", "NOT AVAILABLE"
    try:
        return (
            round(float(_SELF_PROC.cpu_percent(interval=None)), 1),
            round(_SELF_PROC.memory_info().rss / (1024 * 1024), 1),
        )
    except Exception:
        return "NOT AVAILABLE", "NOT AVAILABLE"


def build_summary_payload(
    *,
    cfg: LoadTestConfig,
    telemetry: RunTelemetry,
    endpoint_rows: list[dict[str, Any]],
    started_at_iso: str,
    finished_at_iso: str,
    duration_seconds: float,
    user_classes: list[str],
    cleanup_summary: dict[str, int] | None = None,
    overall_override: dict[str, Any] | None = None,
    overall_percentiles: dict[str, float] | None = None,
    early_exit: bool = False,
) -> dict[str, Any]:
    snap = telemetry.snapshot()
    total_reqs = snap["total_requests"]
    if overall_override:
        overall = overall_override
    else:
        rps = (total_reqs / duration_seconds) if duration_seconds > 0 else 0.0
        redirect_rows = [
            r
            for r in endpoint_rows
            if r.get("method") == "GET" and str(r.get("name", "")).startswith("GET /{short_code}")
        ]
        red_p95 = max((r["p95_ms"] for r in redirect_rows), default=None)
        red_p99 = max((r["p99_ms"] for r in redirect_rows), default=None)
        if overall_percentiles:
            all_avg = overall_percentiles.get("avg_ms")
            all_p50 = overall_percentiles.get("p50_ms")
            all_p90 = overall_percentiles.get("p90_ms")
            all_p95 = overall_percentiles.get("p95_ms")
            all_p99 = overall_percentiles.get("p99_ms")
            all_max = overall_percentiles.get("max_ms")
        else:
            all_p50 = max((r["p50_ms"] for r in endpoint_rows), default=None)
            all_p90 = max((r["p90_ms"] for r in endpoint_rows), default=None)
            all_p95 = max((r["p95_ms"] for r in endpoint_rows), default=None)
            all_p99 = max((r["p99_ms"] for r in endpoint_rows), default=None)
            all_max = max((r["max_ms"] for r in endpoint_rows), default=None)
            all_avg = (
                sum(r["avg_ms"] * r["requests"] for r in endpoint_rows) / sum(r["requests"] for r in endpoint_rows)
                if endpoint_rows and sum(r["requests"] for r in endpoint_rows) > 0
                else None
            )
        overall = {
            "total_requests": total_reqs,
            "successful_requests": total_reqs - snap["failed_requests"],
            "failed_requests": snap["failed_requests"],
            "failure_rate_pct": snap["failure_rate_pct"],
            "rps": round(rps, 2),
            "avg_ms": round(all_avg, 2) if all_avg is not None else "NOT AVAILABLE",
            "median_ms": round(all_p50, 2) if all_p50 is not None else "NOT AVAILABLE",
            "p50_ms": round(all_p50, 2) if all_p50 is not None else "NOT AVAILABLE",
            "p90_ms": round(all_p90, 2) if all_p90 is not None else "NOT AVAILABLE",
            "p95_ms": round(all_p95, 2) if all_p95 is not None else "NOT AVAILABLE",
            "p99_ms": round(all_p99, 2) if all_p99 is not None else "NOT AVAILABLE",
            "max_ms": round(all_max, 2) if all_max is not None else "NOT AVAILABLE",
            "redirect_p95_ms": red_p95,
            "redirect_p99_ms": red_p99,
        }

    verdict, notes = evaluate_verdict(
        total_requests=int(overall["total_requests"]),
        failure_rate_pct=float(overall["failure_rate_pct"]),
        redirect_p95_ms=overall.get("redirect_p95_ms"),
        redirect_p99_ms=overall.get("redirect_p99_ms"),
        http_5xx_count=snap["http_5xx_count"],
        connection_errors=snap["connection_errors"],
        stop_triggered=snap["stop_triggered"],
        thresholds=cfg.thresholds,
        early_exit=early_exit,
    )
    completion_status = (
        "EMERGENCY_STOP" if snap["stop_triggered"] else ("EARLY_EXIT" if early_exit else "COMPLETED")
    )

    last_ops = snap["ops_snapshots"][-1] if snap["ops_snapshots"] else None
    gen_cpu, gen_rss = _sample_local_generator_metrics()
    resource_metrics = {
        "backend_cpu_pct": "NOT AVAILABLE",
        "backend_memory_mb": "NOT AVAILABLE",
        "load_generator_cpu_pct": gen_cpu,
        "load_generator_rss_mb": gen_rss,
        "postgres_pool": last_ops.get("database_pool") if last_ops else "NOT AVAILABLE",
        "db_pool_wait_ms": "NOT AVAILABLE",
        "redis_cache": last_ops.get("redis_cache") if last_ops else "NOT AVAILABLE",
        "redis_streams": last_ops.get("redis_streams") if last_ops else "NOT AVAILABLE",
        "analytics_backlog": last_ops.get("analytics") if last_ops else "NOT AVAILABLE",
        "cache_l1_entries": last_ops.get("cache_l1_entries") if last_ops else "NOT AVAILABLE",
        "cache_l1_hit_rate": last_ops.get("cache_l1_hit_rate") if last_ops else "NOT AVAILABLE",
    }

    return {
        "verdict": verdict,
        "threshold_notes": notes,
        "environment": cfg.env,
        "target_host": cfg.host,
        "profile": cfg.profile,
        "workload": cfg.workload,
        "user_classes": user_classes,
        "users": cfg.users,
        "spawn_rate": cfg.spawn_rate,
        "configured_duration_seconds": cfg.duration_seconds,
        "actual_duration_seconds": round(duration_seconds, 2),
        "started_at": started_at_iso,
        "finished_at": finished_at_iso,
        "overall": overall,
        "http_status_distribution": snap["status_counts"],
        "http_5xx_count": snap["http_5xx_count"],
        "connection_errors": snap["connection_errors"],
        "top_errors": snap["top_errors"],
        "auto_stop": {"triggered": snap["stop_triggered"], "reason": snap["stop_reason"]},
        "early_exit": early_exit,
        "completion_status": completion_status,
        "endpoints": endpoint_rows,
        "resource_metrics": resource_metrics,
        "cleanup": cleanup_summary or {"requested": 0, "deleted": 0, "failed_batches": 0},
        "limitations": [
            "HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.",
            "Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).",
            "Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.",
        ],
    }


def render_markdown_report(summary: dict[str, Any]) -> str:
    ov = summary["overall"]
    rm = summary["resource_metrics"]
    lines = [
        f"# Locust Load Test Report — Verdict: **{summary['verdict']}**",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Environment | `{summary['environment']}` |",
        f"| Target Host | `{summary['target_host']}` |",
        f"| Profile / Workload | `{summary['profile']}` / `{summary['workload']}` |",
        f"| User Classes | `{', '.join(summary['user_classes'])}` |",
        f"| Users / Spawn Rate | `{summary['users']}` / `{summary['spawn_rate']}/s` |",
        (
            f"| Start / Finish (UTC) | `{summary['started_at']}` → `{summary['finished_at']}` "
            f"(`{summary['actual_duration_seconds']}s`) |"
        ),
        f"| Completion Status | `{summary.get('completion_status', 'COMPLETED')}` |",
        f"| Auto-Stop Triggered | `{summary['auto_stop']['triggered']}` {summary['auto_stop']['reason']} |",
        "",
        "## Overall Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Total Requests | {ov['total_requests']} |",
        f"| Successful / Failed | {ov['successful_requests']} / {ov['failed_requests']} ({ov['failure_rate_pct']}%) |",
        f"| Throughput (RPS) | {ov['rps']} |",
        (
            f"| Avg / p50 / p90 / p95 / p99 / Max (ms) | {ov['avg_ms']} / {ov['p50_ms']} / "
            f"{ov['p90_ms']} / {ov['p95_ms']} / {ov['p99_ms']} / {ov['max_ms']} |"
        ),
        f"| HTTP 5xx / Conn Errors | {summary['http_5xx_count']} / {summary['connection_errors']} |",
        "",
        "## HTTP Status Distribution",
        "",
        f"```json\n{json.dumps(summary['http_status_distribution'], indent=2)}\n```",
        "",
        "## Endpoint Breakdown",
        "",
        "| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in summary["endpoints"]:
        lines.append(
            f"| {r['method']} | {r['name']} | {r['requests']} | {r['failures']} | {r['rps']} | "
            f"{r['avg_ms']} | {r['p50_ms']} | {r['p90_ms']} | {r['p95_ms']} | {r['p99_ms']} | {r['max_ms']} |"
        )
    lines.extend(
        [
            "",
            "## Resource & Ops Telemetry",
            "",
            f"```json\n{json.dumps(rm, indent=2)}\n```",
            "",
            "## Threshold Notes & Violations",
            "",
        ]
    )
    if summary["threshold_notes"]:
        lines.extend(f"- {note}" for note in summary["threshold_notes"])
    else:
        lines.append("- None — all configured thresholds passed.")
    lines.extend(["", "## Top Errors", ""])
    if summary["top_errors"]:
        lines.extend(f"- `{err}` (×{cnt})" for err, cnt in summary["top_errors"].items())
    else:
        lines.append("- None")
    lines.extend(
        [
            "",
            "## Test-Owned Data Cleanup",
            "",
            f"`{json.dumps(summary['cleanup'])}`",
            "",
            "## Limitations & Caveats",
            "",
        ]
    )
    lines.extend(f"- {lim}" for lim in summary["limitations"])
    return "\n".join(lines) + "\n"


def write_reports(run_dir: Path, summary: dict[str, Any], *, secrets: tuple[str, ...] = ()) -> dict[str, Path]:
    run_dir.mkdir(parents=True, exist_ok=True)
    json_text = redact_secrets(json.dumps(summary, indent=2), secrets)
    md_text = redact_secrets(render_markdown_report(summary), secrets)
    json_path = run_dir / "summary.json"
    md_path = run_dir / "summary.md"
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    return {"summary_json": json_path, "summary_md": md_path}
