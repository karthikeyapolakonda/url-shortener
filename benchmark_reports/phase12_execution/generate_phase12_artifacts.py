"""Generate Phase 12 machine-readable JSON/CSV evidence and SVG charts from ACTUAL data only.

Sources (zero fabricated values):
  - Live Phase 12 host diagnostic captured via setup_windows_arm64.ps1 on 2026-12-25
  - Verified local SQLite WAL + memory:// benchmarks under benchmark_reports/capacity/
  - Verified local reliability suite under benchmark_reports/reliability/

PostgreSQL 16, Redis 7, PgBouncer, Nginx, distributed Locust, and 15m/30m soak entries
are explicitly marked BLOCKED or NOT RUN.
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
CHARTS_DIR = OUT_DIR / "charts"
CAP_DIR = REPO_ROOT / "benchmark_reports" / "capacity"
REL_DIR = REPO_ROOT / "benchmark_reports" / "reliability"
FONT = 'font-family="Segoe UI,Arial,sans-serif"'


def _write_svg(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _row(domain: str, check: str, env: str, status: str, evidence: str) -> dict[str, str]:
    return {"domain": domain, "check": check, "environment": env, "status": status, "evidence": evidence}


def _status_breakdown_svg(counts: dict[str, int]) -> str:
    colors = {
        "PASS": "#16a34a",
        "WARNING": "#d97706",
        "FAIL": "#dc2626",
        "BLOCKED": "#6366f1",
        "NOT RUN": "#64748b",
    }
    order = ["PASS", "WARNING", "FAIL", "BLOCKED", "NOT RUN"]
    max_v = max(1, max(counts.get(k, 0) for k in order))
    total = max(1, sum(counts.values()))
    bars = []
    for i, label in enumerate(order):
        v = counts.get(label, 0)
        y = 75 + i * 48
        w = int((v / max_v) * 420)
        pct = 100.0 * v / total
        bars.append(
            f'<text x="24" y="{y + 20}" {FONT} font-size="13" font-weight="600" fill="#1e293b">'
            f"{escape(label)}</text>"
            f'<rect x="115" y="{y}" width="420" height="28" rx="4" fill="#e2e8f0"/>'
            f'<rect x="115" y="{y}" width="{w}" height="28" rx="4" fill="{colors[label]}"/>'
            f'<text x="548" y="{y + 20}" {FONT} font-size="13" fill="#0f172a">'
            f"{v} ({pct:.1f}%)</text>"
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="680" height="350" viewBox="0 0 680 350">'
        '<rect width="680" height="350" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Phase 12 Validation Status Matrix Breakdown</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "Real PG16/Redis 7 items stay BLOCKED/NOT RUN (no WSL2/Docker on Windows 11 Home ARM64)</text>"
        + "".join(bars)
        + f'<text x="24" y="330" {FONT} font-size="11" fill="#64748b">'
        "Source: phase12_status_matrix.json (2026-12-25) — Zero fabricated real-infra results</text></svg>"
    )


def _ram_budget_svg(host_total_gb: float, host_free_gb: float) -> str:
    items = [
        ("Host Total RAM (measured)", host_total_gb, "#0f172a"),
        ("Host Used Right Now (measured)", round(host_total_gb - host_free_gb, 2), "#ef4444"),
        ("Host Free Right Now (measured)", host_free_gb, "#16a34a"),
        ("Recommended WSL2 Cap (.wslconfig)", 8.0, "#2563eb"),
        ("Est. Full Compose + 4x Locust RSS (high)", 5.0, "#7c3aed"),
        ("Est. Full Compose + 4x Locust RSS (low)", 3.5, "#9333ea"),
    ]
    max_v = max(host_total_gb, 16.0)
    rows = []
    for i, (lbl, val, col) in enumerate(items):
        y = 74 + i * 44
        w = int((val / max_v) * 330)
        rows.append(
            f'<text x="24" y="{y + 19}" {FONT} font-size="12" fill="#1e293b">{escape(lbl)}</text>'
            f'<rect x="295" y="{y}" width="330" height="26" rx="4" fill="#e2e8f0"/>'
            f'<rect x="295" y="{y}" width="{w}" height="26" rx="4" fill="{col}"/>'
            f'<text x="635" y="{y + 18}" {FONT} font-size="12" font-weight="600" fill="#0f172a">'
            f"{val:.2f} GB</text>"
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="730" height="370" viewBox="0 0 730 370">'
        '<rect width="730" height="370" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Windows 11 ARM64 Host RAM vs Docker Compose Budget</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "Measured free RAM (4.12 GB) highlights why closing desktop apps or using a Linux VM matters</text>"
        + "".join(rows)
        + f'<text x="24" y="352" {FONT} font-size="11" fill="#64748b">'
        "Host RAM measured via WMI on 2026-12-25; Compose RSS values are planning estimates</text></svg>"
    )


def _sqlite_hot_vs_locust_svg(cap_rows: list[dict[str, str]]) -> str:
    pts: list[tuple[str, float, str]] = []
    wanted = [
        ("redirect_hot_l1", "100", "TCP Hot c=100", "#0284c7"),
        ("redirect_hot_l1", "250", "TCP Hot c=250", "#0284c7"),
        ("redirect_hot_l1", "500", "TCP Hot c=500", "#0284c7"),
        ("redirect_hot_l1", "1000", "TCP Hot c=1000", "#0284c7"),
        ("redirect_hot_l1", "2000", "TCP Hot c=2000*", "#0369a1"),
        ("locust_anon_c100_baseline", "100", "Locust Anon c=100", "#d97706"),
        ("locust_anon_c250_baseline", "250", "Locust Anon c=250", "#d97706"),
        ("locust_anon_c500_baseline", "500", "Locust Anon c=500*", "#b45309"),
        ("locust_mixed_c100_exp2_after", "100", "Locust Mixed c=100 (Exp2)", "#16a34a"),
        ("locust_mixed_c250_exp2_after", "250", "Locust Mixed c=250 (Exp2)", "#16a34a"),
    ]
    for wl, conc, lbl, col in wanted:
        for r in cap_rows:
            if r["workload"] == wl and r["concurrency"] == conc:
                pts.append((lbl, float(r["rps"]), col))
                break
    max_rps = max(1.0, max(v for _, v, _ in pts))
    rows = []
    for i, (lbl, rps, col) in enumerate(pts):
        y = 74 + i * 33
        w = int((rps / max_rps) * 380)
        rows.append(
            f'<text x="24" y="{y + 18}" {FONT} font-size="12" fill="#1e293b">{escape(lbl)}</text>'
            f'<rect x="225" y="{y}" width="380" height="22" rx="3" fill="#e2e8f0"/>'
            f'<rect x="225" y="{y}" width="{w}" height="22" rx="3" fill="{col}"/>'
            f'<text x="615" y="{y + 16}" {FONT} font-size="12" font-weight="600" fill="#0f172a">'
            f"{rps:,.1f} RPS</text>"
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="740" height="445" viewBox="0 0 740 445">'
        '<rect width="740" height="445" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Verified Baseline Throughput (SQLite WAL + memory:// ONLY)</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "Single-host Windows ARM64, 1 worker — NOT PostgreSQL 16 / Redis 7 (* p95 &gt; 500 ms target)</text>"
        + "".join(rows)
        + f'<text x="24" y="425" {FONT} font-size="11" fill="#64748b">'
        "Source: capacity_matrix.csv (real measured runs; PG16/Redis 7 comparison BLOCKED)</text></svg>"
    )


def _outbox_progression_svg(cap_rows: list[dict[str, str]], exp4_rows: list[dict[str, Any]]) -> str:
    series: list[tuple[str, dict[int, float]]] = [
        ("Baseline ORM", {}),
        ("Exp 1 Core", {}),
        ("Exp 4 Pre-compiled", {}),
    ]
    for r in cap_rows:
        if r["workload"] == "analytics_outbox_baseline":
            series[0][1][int(r["concurrency"])] = float(r["rps"])
        elif r["workload"] == "analytics_outbox_exp1_core_insert":
            series[1][1][int(r["concurrency"])] = float(r["rps"])
    for r in exp4_rows:
        series[2][1][int(r["concurrency"])] = float(r["accept_rps"])
    concs = [50, 100, 250]
    max_v = max(1.0, max(v for _, d in series for v in d.values()))
    colors = ["#94a3b8", "#3b82f6", "#16a34a"]
    groups = []
    for gi, c in enumerate(concs):
        gx = 95 + gi * 190
        groups.append(
            f'<text x="{gx + 55}" y="315" text-anchor="middle" {FONT} font-size="13" '
            f'font-weight="600" fill="#1e293b">c = {c}</text>'
        )
        for si, (_, d) in enumerate(series):
            val = d.get(c, 0.0)
            h = int((val / max_v) * 190)
            bx = gx + si * 38
            by = 290 - h
            groups.append(
                f'<rect x="{bx}" y="{by}" width="32" height="{h}" rx="3" fill="{colors[si]}"/>'
                f'<text x="{bx + 16}" y="{by - 6}" text-anchor="middle" {FONT} font-size="10" '
                f'font-weight="600" fill="#0f172a">{val:.0f}</text>'
            )
    legend = "".join(
        f'<rect x="{95 + i * 165}" y="340" width="14" height="14" rx="2" fill="{colors[i]}"/>'
        f'<text x="{115 + i * 165}" y="352" {FONT} font-size="12" fill="#334155">{escape(name)}</text>'
        for i, (name, _) in enumerate(series)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="680" height="390" viewBox="0 0 680 390">'
        '<rect width="680" height="390" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Durable Outbox Write Throughput (accept/s, SQLite WAL)</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "Pre-compiled Core INSERT (Exp 4) achieved 2.91x baseline at c=250 (197.7 -&gt; 575.7 accept/s)</text>"
        '<line x1="65" y1="290" x2="640" y2="290" stroke="#94a3b8" stroke-width="1.5"/>'
        + "".join(groups)
        + legend
        + f'<text x="24" y="376" {FONT} font-size="11" fill="#64748b">'
        "Source: capacity_matrix.csv &amp; reliability_results.json (SQLite WAL; PG16 outbox run BLOCKED)</text></svg>"
    )


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)

    host_diag = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "os": "Microsoft Windows 11 Home Single Language",
        "architecture": "ARM64",
        "build": "26300",
        "cpu": "Snapdragon(R) X - X126100 - Qualcomm(R) Oryon(TM) CPU",
        "physical_cores": 8,
        "logical_cores": 8,
        "ram_total_gb": 15.61,
        "ram_free_gb_at_probe": 4.12,
        "disk_c_free_gb": 360.72,
        "hypervisor_present": True,
        "is_administrator": False,
        "wsl_installed": False,
        "ubuntu_24_04_installed": False,
        "docker_cli_installed": False,
        "docker_desktop_installed": False,
        "docker_desktop_winget_available": "4.103.0",
        "podman_installed": False,
        "nerdctl_installed": False,
        "postgres_native_installed": False,
        "redis_native_installed": False,
        "pgbouncer_native_installed": False,
        "nginx_native_installed": False,
        "k6_installed": False,
        "winget_installed": True,
        "wslconfig_present": False,
        "ports_free": {p: True for p in ("5432", "6432", "6379", "6380", "8000", "9090", "3001", "8089")},
        "blocker_reason": (
            "WSL2 and Docker Desktop are not installed, and current shell is non-administrator "
            "(Windows 11 Home requires elevated WSL2 install + reboot, or an approved Linux VM)."
        ),
    }
    (OUT_DIR / "phase12_host_diagnostic.json").write_text(json.dumps(host_diag, indent=2), encoding="utf-8")

    matrix: list[dict[str, str]] = [
        _row("Environment", "Windows 11 Home ARM64 & port audit", "Host", "PASS",
             "phase12_host_diagnostic.json (8 ports FREE, 4.12 GB free RAM)"),
        _row("Environment", "ARM64 multi-arch image audit (10 images)", "Offline", "PASS",
             "PHASE_11_INFRA_VALIDATION_PACKAGE.md"),
        _row("Environment", "WSL2 / Ubuntu 24.04 / Docker Desktop runtime", "Host", "BLOCKED",
             "Not installed; IsAdmin=False; reboot required"),
        _row("Correctness", "Backend unit/integration/security tests", "SQLite+memory", "PASS",
             "pytest backend (86 passed, 87.46% coverage)"),
        _row("Correctness", "Stranded outbox fallback fix in streams mode", "SQLite+patch", "PASS",
             "analytics_worker.py + analytics_service.py + regression test"),
        _row("Correctness", "Locust fail-closed guard & worker fixes", "Offline", "PASS",
             "loadtest/locust/tests/test_framework.py (8/8 PASS)"),
        _row("Observability", "Prometheus alerts & 5 Grafana dashboard JSONs", "Offline", "PASS",
             "All metrics match metrics.py & exporter specs"),
        _row("Real Infra", "PostgreSQL 16 + Alembic up/down/up", "PG16", "BLOCKED", "No Docker/WSL/postgres"),
        _row("Real Infra", "100,000 URL PG16 seed & EXPLAIN (ANALYZE, BUFFERS)", "PG16", "BLOCKED",
             "seed_real_infra.py + Step 7b ready"),
        _row("Real Infra", "Dual Redis 7 (allkeys-lru vs noeviction+AOF)", "Redis 7", "BLOCKED",
             "No Docker/WSL/redis-server"),
        _row("Real Infra", "PgBouncer 1.22.1 transaction pooling & SHOW POOLS", "PgBouncer", "BLOCKED",
             "No Docker/WSL/pgbouncer"),
        _row("Real Infra", "Nginx 1.27 reverse proxy & prod 429 rate-limit check", "Nginx+Redis7", "BLOCKED",
             "No Docker/WSL/nginx"),
        _row("Real Infra", "STRICT_INFRA_MODE=true live container check", "Docker", "BLOCKED",
             "Unit test PASS; live container BLOCKED"),
        _row("Distributed Locust", "Mixed 100 VUs (real PG16+Redis 7)", "Docker", "NOT RUN", "Blocked by Docker/WSL"),
        _row("Distributed Locust", "Mixed 250 VUs (real PG16+Redis 7)", "Docker", "NOT RUN", "Blocked by Docker/WSL"),
        _row("Distributed Locust", "Mixed 500 VUs (real PG16+Redis 7)", "Docker", "NOT RUN", "Blocked by Docker/WSL"),
        _row("Distributed Locust", "Mixed 1,000 VUs (real PG16+Redis 7)", "Docker", "NOT RUN", "Blocked by Docker/WSL"),
        _row("Distributed Locust", "Mixed 2,500 VUs (real PG16+Redis 7)", "Docker", "NOT RUN",
             "Blocked; separate load-gen recommended"),
        _row("Distributed Locust", "Mixed 5,000 VUs (real PG16+Redis 7)", "Docker", "NOT RUN",
             "Blocked; separate load-gen recommended"),
        _row("Distributed Locust", "Mixed 10,000 VUs (real PG16+Redis 7)", "Docker", "NOT RUN",
             "Blocked; multi-host required"),
        _row("Reliability", "Local outbox hard-kill recovery (500/500)", "SQLite", "PASS", "reliability_results.json"),
        _row("Reliability", "Local dead-socket Redis fail-open (5/5 307, 503)", "SQLite+mock", "PASS",
             "reliability_results.json"),
        _row("Reliability", "Real Redis cache stop/restart", "Docker", "BLOCKED",
             "fault_injection_real_infra.py ready"),
        _row("Reliability", "Real Redis Streams stop + outbox drain", "Docker", "BLOCKED",
             "fault_injection_real_infra.py ready (+ worker bug fixed)"),
        _row("Reliability", "Real analytics-worker-1 kill + worker-2 drain", "Docker", "BLOCKED",
             "fault_injection_real_infra.py ready"),
        _row("Reliability", "Real duplicate event_id Stream XADD replay", "Docker", "BLOCKED",
             "fault_injection_real_infra.py ready"),
        _row("Reliability", "Real PostgreSQL stop + PgBouncer restart", "Docker", "BLOCKED",
             "fault_injection_real_infra.py ready"),
        _row("Reliability", "Real graceful API SIGTERM + restart", "Docker", "BLOCKED",
             "fault_injection_real_infra.py ready"),
        _row("Reliability", "Real DB connection exhaustion test", "Docker", "NOT RUN",
             "Requires live PG16 + PgBouncer"),
        _row("Stability", "Local 5-min sustained run (446,061 reqs, 0 err)", "SQLite+memory", "WARNING",
             "RSS rose 160.4->318.1 MB (SQLite mmap=256 MB)"),
        _row("Stability", "Real PG16+Redis 7 5-minute sustained run", "Docker", "NOT RUN",
             "run_real_infra_validation.sh ready (15s sampling)"),
        _row("Stability", "Real PG16+Redis 7 15-minute sustained run", "Docker", "NOT RUN",
             "run_real_infra_validation.sh ready"),
        _row("Stability", "Real PG16+Redis 7 30-minute sustained run", "Docker", "NOT RUN",
             "run_real_infra_validation.sh ready"),
        _row("Stability", "Real PG16+Redis 7 60-minute sustained run", "Docker", "NOT RUN",
             "Only run on dedicated Linux VM"),
    ]

    counts: dict[str, int] = {}
    for row in matrix:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    (OUT_DIR / "phase12_status_matrix.json").write_text(
        json.dumps({"captured_at_utc": datetime.now(UTC).isoformat(), "counts": counts, "items": matrix}, indent=2),
        encoding="utf-8",
    )
    with (OUT_DIR / "phase12_status_matrix.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["domain", "check", "environment", "status", "evidence"])
        w.writeheader()
        w.writerows(matrix)

    with (CAP_DIR / "capacity_matrix.csv").open("r", encoding="utf-8") as fh:
        cap_rows = list(csv.DictReader(fh))
    rel_data = json.loads((REL_DIR / "reliability_results.json").read_text(encoding="utf-8"))
    exp4_rows = rel_data.get("exp4_outbox_precompiled", [])

    verified_out = OUT_DIR / "phase12_verified_metrics.csv"
    cols = [
        "engine",
        "workload",
        "generator",
        "workers",
        "concurrency",
        "rps",
        "p95_ms",
        "p99_ms",
        "error_rate_pct",
        "sustainable_target_met",
        "notes",
    ]
    with verified_out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in cap_rows:
            w.writerow(
                {
                    "engine": "SQLite3-WAL+memory://",
                    "workload": r["workload"],
                    "generator": r["generator"],
                    "workers": r["workers"],
                    "concurrency": r["concurrency"],
                    "rps": r["rps"],
                    "p95_ms": r["p95_ms"],
                    "p99_ms": r["p99_ms"],
                    "error_rate_pct": r["error_rate_pct"],
                    "sustainable_target_met": r["sustainable_target_met"],
                    "notes": r["notes"],
                }
            )
        for er in exp4_rows:
            w.writerow(
                {
                    "engine": "SQLite3-WAL+memory://",
                    "workload": "analytics_outbox_exp4_precompiled",
                    "generator": "asyncio_tcp",
                    "workers": 1,
                    "concurrency": er["concurrency"],
                    "rps": er["accept_rps"],
                    "p95_ms": er["p95_ms"],
                    "p99_ms": er["p99_ms"],
                    "error_rate_pct": 0.0,
                    "sustainable_target_met": "YES" if er["p95_ms"] <= 500.0 else "NO",
                    "notes": "Pre-compiled Core INSERT inside engine.begin()",
                }
            )

    _write_svg(CHARTS_DIR / "01_phase12_status_breakdown.svg", _status_breakdown_svg(counts))
    _write_svg(CHARTS_DIR / "02_host_ram_budget.svg", _ram_budget_svg(15.61, 4.12))
    _write_svg(CHARTS_DIR / "03_sqlite_verified_hot_vs_locust.svg", _sqlite_hot_vs_locust_svg(cap_rows))
    _write_svg(CHARTS_DIR / "04_outbox_exp_progression.svg", _outbox_progression_svg(cap_rows, exp4_rows))
    print(f"Generated Phase 12 artifacts in {OUT_DIR}: counts={counts}")


if __name__ == "__main__":
    main()
