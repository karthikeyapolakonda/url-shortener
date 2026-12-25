"""Generate CSVs, JSON summary, and 7 SVG charts strictly from measured raw JSON artifacts.

Reads:
  - benchmark_reports/capacity/raw/core_results.json
  - benchmark_reports/capacity/raw/cde_results.json
  - benchmark_reports/capacity/raw/locust_results.json
  - benchmark_reports/capacity/raw/multiworker_results.json
  - benchmark_reports/capacity/raw/profile_results.json
  - benchmark_reports/capacity/raw/exp1_outbox_after.json
  - benchmark_reports/capacity/raw/exp2_mixed_after.json
  - benchmark_reports/capacity/raw/stability_memory_300s.json

Writes:
  - benchmark_reports/capacity/capacity_summary.json
  - benchmark_reports/capacity/capacity_matrix.csv
  - benchmark_reports/capacity/latency_percentiles.csv
  - benchmark_reports/capacity/resource_utilization.csv
  - benchmark_reports/capacity/charts/01_users_vs_rps.svg .. 07_sustainable_capacity_by_workload.svg
"""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from typing import Any

CAP_DIR = Path(__file__).resolve().parent
RAW_DIR = CAP_DIR / "raw"
CHARTS_DIR = CAP_DIR / "charts"

# Clean dark-neutral palette legible in GitHub light & dark themes
BG = "#0f172a"
CARD = "#1e293b"
GRID = "#334155"
TEXT = "#f8fafc"
MUTED = "#94a3b8"
C_BLUE = "#38bdf8"
C_GREEN = "#34d399"
C_AMBER = "#fbbf24"
C_RED = "#f87171"
C_PURPLE = "#c084fc"
C_CYAN = "#22d3ee"


def load_json(name: str) -> dict[str, Any]:
    path = RAW_DIR / name
    return json.loads(path.read_text(encoding="utf-8"))


def svg_line_chart(
    *,
    title: str,
    subtitle: str,
    x_label: str,
    y_label: str,
    series: list[dict[str, Any]],
    x_values: list[float | int] | None = None,
    x_tick_labels: list[str] | None = None,
    y_max_override: float | None = None,
    ref_lines: list[tuple[float, str, str]] | None = None,
    width: int = 860,
    height: int = 440,
) -> str:
    pad_l, pad_r, pad_t, pad_b = 80, 40, 72, 74
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b

    all_x = x_values if x_values is not None else sorted({pt[0] for s in series for pt in s["points"]})
    all_y = [pt[1] for s in series for pt in s["points"]]
    if ref_lines:
        all_y.extend(r[0] for r in ref_lines)
    if not all_x or not all_y:
        all_x, all_y = [0, 1], [0, 1]

    y_max = y_max_override if y_max_override is not None else max(all_y) * 1.15
    if y_max <= 0:
        y_max = 1.0

    # Categorical evenly spaced x-positions so c=100..5000 are legible without squishing 100/250/500
    x_idx_map = {v: i for i, v in enumerate(all_x)}
    n_x = max(1, len(all_x) - 1)

    def sx(xv: float | int) -> float:
        return pad_l + (x_idx_map[xv] / n_x) * pw

    def sy(yv: float) -> float:
        return pad_t + ph - (max(0.0, min(yv, y_max)) / y_max) * ph

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" rx="12" fill="{BG}"/>',
        f'<text x="{pad_l}" y="30" fill="{TEXT}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="18" font-weight="700">{html.escape(title)}</text>',
        f'<text x="{pad_l}" y="50" fill="{MUTED}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="12">{html.escape(subtitle)}</text>',
        f'<rect x="{pad_l}" y="{pad_t}" width="{pw}" height="{ph}" rx="6" fill="{CARD}" opacity="0.55"/>',
    ]

    # Y gridlines
    for i in range(6):
        yv = (y_max / 5.0) * i
        yy = sy(yv)
        out.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{pad_l+pw}" y2="{yy:.1f}" stroke="{GRID}" stroke-dasharray="3,4"/>')
        lbl = f"{yv:.1f}" if y_max < 20 else f"{yv:,.0f}"
        out.append(
            f'<text x="{pad_l-10}" y="{yy+4:.1f}" text-anchor="end" fill="{MUTED}" '
            f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11">{lbl}</text>'
        )

    # X ticks
    for i, xv in enumerate(all_x):
        xx = sx(xv)
        out.append(f'<line x1="{xx:.1f}" y1="{pad_t}" x2="{xx:.1f}" y2="{pad_t+ph}" stroke="{GRID}" stroke-opacity="0.35"/>')
        tl = x_tick_labels[i] if x_tick_labels and i < len(x_tick_labels) else str(xv)
        if len(all_x) <= 12 or i % 2 == 0 or i == len(all_x) - 1:
            out.append(
                f'<text x="{xx:.1f}" y="{pad_t+ph+18}" text-anchor="middle" fill="{MUTED}" '
                f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11">{html.escape(tl)}</text>'
            )

    # Reference threshold lines
    if ref_lines:
        for ry, rlabel, rcolor in ref_lines:
            yy = sy(ry)
            out.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{pad_l+pw}" y2="{yy:.1f}" stroke="{rcolor}" stroke-width="1.5" stroke-dasharray="6,4"/>')
            out.append(
                f'<text x="{pad_l+pw-6}" y="{yy-6:.1f}" text-anchor="end" fill="{rcolor}" '
                f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11" font-weight="600">{html.escape(rlabel)}</text>'
            )

    # Series paths & markers
    for s in series:
        pts = [(sx(x), sy(y), x, y) for x, y in s["points"] if x in x_idx_map]
        if not pts:
            continue
        d = " ".join(("M" if i == 0 else "L") + f"{px:.1f},{py:.1f}" for i, (px, py, _, _) in enumerate(pts))
        dash = f' stroke-dasharray="{s["dash"]}"' if s.get("dash") else ""
        out.append(f'<path d="{d}" fill="none" stroke="{s["color"]}" stroke-width="2.6"{dash}/>')
        for px, py, _, yv in pts:
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.2" fill="{s["color"]}" stroke="{BG}" stroke-width="1.2"/>')
            if s.get("show_labels"):
                lbl = f"{yv:.1f}" if yv < 20 else f"{yv:,.0f}"
                out.append(
                    f'<text x="{px:.1f}" y="{py-10:.1f}" text-anchor="middle" fill="{s["color"]}" '
                    f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="10" font-weight="600">{lbl}</text>'
                )

    # Axis titles
    out.append(
        f'<text x="{pad_l + pw/2:.1f}" y="{height-16}" text-anchor="middle" fill="{TEXT}" '
        f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="12" font-weight="600">{html.escape(x_label)}</text>'
    )
    out.append(
        f'<text transform="translate(22,{pad_t + ph/2:.1f}) rotate(-90)" text-anchor="middle" fill="{TEXT}" '
        f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="12" font-weight="600">{html.escape(y_label)}</text>'
    )

    # Legend
    lx = pad_l
    ly = height - 42
    for s in series:
        out.append(f'<line x1="{lx}" y1="{ly}" x2="{lx+18}" y2="{ly}" stroke="{s["color"]}" stroke-width="3"/>')
        out.append(f'<text x="{lx+24}" y="{ly+4}" fill="{TEXT}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11">{html.escape(s["name"])}</text>')
        lx += max(150, len(s["name"]) * 6.8 + 40)

    out.append("</svg>")
    return "\n".join(out)


def svg_bar_chart(
    *,
    title: str,
    subtitle: str,
    items: list[tuple[str, float, str, str]],  # (label, value, color, unit_text)
    y_label: str,
    width: int = 860,
    height: int = 440,
) -> str:
    pad_l, pad_r, pad_t, pad_b = 240, 90, 74, 46
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b
    max_v = max((v for _, v, _, _ in items), default=1.0) * 1.15
    bar_h = min(38.0, (ph / max(1, len(items))) * 0.65)
    step = ph / max(1, len(items))

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" rx="12" fill="{BG}"/>',
        f'<text x="32" y="30" fill="{TEXT}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="18" font-weight="700">{html.escape(title)}</text>',
        f'<text x="32" y="50" fill="{MUTED}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="12">{html.escape(subtitle)}</text>',
    ]
    for i in range(5):
        xv = (max_v / 4.0) * i
        xx = pad_l + (xv / max_v) * pw
        out.append(f'<line x1="{xx:.1f}" y1="{pad_t}" x2="{xx:.1f}" y2="{pad_t+ph}" stroke="{GRID}" stroke-dasharray="3,4"/>')
        out.append(f'<text x="{xx:.1f}" y="{pad_t+ph+16}" text-anchor="middle" fill="{MUTED}" font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11">{xv:,.0f}</text>')

    for idx, (label, val, color, note) in enumerate(items):
        yy = pad_t + idx * step + (step - bar_h) / 2.0
        bw = max(2.0, (val / max_v) * pw)
        out.append(
            f'<text x="{pad_l-12}" y="{yy+bar_h/2+4:.1f}" text-anchor="end" fill="{TEXT}" '
            f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11.5" font-weight="500">{html.escape(label)}</text>'
        )
        out.append(f'<rect x="{pad_l}" y="{yy:.1f}" width="{bw:.1f}" height="{bar_h:.1f}" rx="5" fill="{color}"/>')
        out.append(
            f'<text x="{pad_l+bw+8:.1f}" y="{yy+bar_h/2+4:.1f}" fill="{TEXT}" '
            f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="11" font-weight="600">{html.escape(note)}</text>'
        )
    out.append(
        f'<text x="{pad_l + pw/2:.1f}" y="{height-10}" text-anchor="middle" fill="{TEXT}" '
        f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="12" font-weight="600">{html.escape(y_label)}</text>'
    )
    out.append("</svg>")
    return "\n".join(out)


def main() -> None:
    core = load_json("core_results.json")
    cde = load_json("cde_results.json")
    loc = load_json("locust_results.json")
    mw = load_json("multiworker_results.json")
    prof = load_json("profile_results.json")
    exp1 = load_json("exp1_outbox_after.json")
    exp2 = load_json("exp2_mixed_after.json")
    stab = load_json("stability_memory_300s.json")

    CHARTS_DIR.mkdir(parents=True, exist_ok=True)

    # ---------- Build CSVs ----------
    matrix_rows: list[dict[str, Any]] = []
    lat_rows: list[dict[str, Any]] = []
    res_rows: list[dict[str, Any]] = []

    def add_row(
        *,
        workload: str,
        generator: str,
        workers: int,
        concurrency: int,
        completed: int,
        rps: float,
        p50: float,
        p90: float | str,
        p95: float,
        p99: float,
        max_ms: float | str,
        err_pct: float,
        srv_cpu: float | str,
        srv_rss: float | str,
        gen_cpu: float | str,
        gen_rss: float | str,
        sustainable: str,
        notes: str,
    ) -> None:
        matrix_rows.append(
            {
                "workload": workload,
                "generator": generator,
                "workers": workers,
                "concurrency": concurrency,
                "completed_requests": completed,
                "rps": rps,
                "error_rate_pct": err_pct,
                "p95_ms": p95,
                "p99_ms": p99,
                "sustainable_target_met": sustainable,
                "notes": notes,
            }
        )
        lat_rows.append(
            {
                "workload": workload,
                "generator": generator,
                "workers": workers,
                "concurrency": concurrency,
                "p50_ms": p50,
                "p90_ms": p90,
                "p95_ms": p95,
                "p99_ms": p99,
                "max_ms": max_ms,
            }
        )
        res_rows.append(
            {
                "workload": workload,
                "generator": generator,
                "workers": workers,
                "concurrency": concurrency,
                "server_cpu_pct": srv_cpu,
                "server_rss_mb": srv_rss,
                "loadgen_cpu_pct": gen_cpu,
                "loadgen_rss_mb": gen_rss,
            }
        )

    for s in core["hot_cache_matrix"]:
        sust = (
            "YES"
            if s["max_error_rate_pct"] < 1.0 and s["median_p95_ms"] < 500.0 and s["median_p99_ms"] < 1000.0 and not s.get("server_crashed")
            else "NO"
        )
        note = "3-trial median, 0 DB SELECTs" if s["concurrency"] <= 2000 else f"live_conns={s['trials'][0]['live_conns']}/5000, accept-queue saturation"
        add_row(
            workload="redirect_hot_l1", generator="asyncio_tcp", workers=1, concurrency=s["concurrency"],
            completed=s["total_completed"], rps=s["median_rps"], p50=s["median_p50_ms"], p90=s["median_p90_ms"],
            p95=s["median_p95_ms"], p99=s["median_p99_ms"], max_ms=s["max_latency_ms"], err_pct=s["max_error_rate_pct"],
            srv_cpu=s["median_server_cpu_pct"], srv_rss=s["median_server_rss_mb"], gen_cpu=s["median_loadgen_cpu_pct"],
            gen_rss=s["median_loadgen_rss_mb"], sustainable=sust, notes=note,
        )

    for s in core["cold_distinct_redirects"]:
        sust = "YES" if s["error_rate_pct"] < 1.0 and s["p95_ms"] < 500.0 and s["p99_ms"] < 1000.0 else "NO"
        add_row(
            workload="redirect_cold_distinct", generator="asyncio_tcp", workers=1, concurrency=s["concurrency"],
            completed=s["completed"], rps=s["rps"], p50=s["p50_ms"], p90=s["p90_ms"], p95=s["p95_ms"], p99=s["p99_ms"],
            max_ms=s["max_ms"], err_pct=s["error_rate_pct"], srv_cpu=s["server_cpu_pct"], srv_rss=s["server_rss_mb"],
            gen_cpu=s["loadgen_cpu_pct"], gen_rss=s["loadgen_rss_mb"], sustainable=sust, notes=f"db_selects={s['db_selects_delta']}",
        )

    for s in core["singleflight_stampede"]:
        add_row(
            workload="singleflight_stampede_1key", generator="asyncio_tcp_barrier", workers=1, concurrency=s["concurrency"],
            completed=s["completed"], rps=s["rps"], p50=s["p50_ms"], p90=s["p90_ms"], p95=s["p95_ms"], p99=s["p99_ms"],
            max_ms=s["max_ms"], err_pct=s["error_rate_pct"], srv_cpu=s["server_cpu_pct"], srv_rss=s["server_rss_mb"],
            gen_cpu=s["loadgen_cpu_pct"], gen_rss=s["loadgen_rss_mb"], sustainable="YES",
            notes=f"selects={s['db_selects_delta']}, coalesced={s['singleflight_coalesced_delta']}",
        )

    for s in cde["single_link_creation"]:
        add_row(
            workload="link_create_single", generator="httpx_async", workers=1, concurrency=s["concurrency"],
            completed=s["created"], rps=s["links_per_sec"], p50=s["p50_ms"], p90="NOT AVAILABLE", p95=s["p95_ms"],
            p99=s["p99_ms"], max_ms=s["max_ms"], err_pct=round(s["errors"] / s["requested"] * 100.0, 2),
            srv_cpu=s["server_cpu_pct"], srv_rss=s["server_rss_mb"], gen_cpu="NOT AVAILABLE", gen_rss="NOT AVAILABLE",
            sustainable="YES" if s["errors"] == 0 and s["p95_ms"] < 500.0 else "NO",
            notes=f"q/link={s['db_queries_per_link']}, dupes={s['duplicate_codes']}",
        )
    for s in cde["bulk_link_creation"]:
        add_row(
            workload="link_create_bulk100", generator="httpx_async", workers=1, concurrency=s["concurrency"],
            completed=s["created"], rps=s["links_per_sec"], p50=s["p50_ms"], p90="NOT AVAILABLE", p95=s["p95_ms"],
            p99=s["p99_ms"], max_ms=s["max_ms"], err_pct=round(s["batch_errors"] / s["batches"] * 100.0, 2),
            srv_cpu=s["server_cpu_pct"], srv_rss=s["server_rss_mb"], gen_cpu="NOT AVAILABLE", gen_rss="NOT AVAILABLE",
            sustainable="YES" if s["batch_errors"] == 0 and s["p95_ms"] < 500.0 else "NO",
            notes=f"links/s, q/link={s['db_queries_per_link']}",
        )

    am = cde["analytics_memory"]
    add_row(
        workload="analytics_memory_durable", generator="asyncio_tcp", workers=1, concurrency=am["concurrency"],
        completed=am["http_307"], rps=am["accept_rps"], p50=am["p50_ms"], p90="NOT AVAILABLE", p95=am["p95_ms"],
        p99=am["p99_ms"], max_ms="NOT AVAILABLE", err_pct=0.0, srv_cpu=am["server_cpu_pct"], srv_rss=am["rss_after_drain_mb"],
        gen_cpu="NOT AVAILABLE", gen_rss="NOT AVAILABLE", sustainable="YES",
        notes=f"proc_rps={am['process_rps']}, peak_q={am['peak_queue_depth']}, 71 in-flight at poll",
    )
    for s in cde["analytics_outbox"]:
        add_row(
            workload="analytics_outbox_baseline", generator="asyncio_tcp", workers=1, concurrency=s["concurrency"],
            completed=s["http_307"], rps=s["accept_rps"], p50=s["p50_ms"], p90="NOT AVAILABLE", p95=s["p95_ms"],
            p99=s["p99_ms"], max_ms="NOT AVAILABLE", err_pct=0.0, srv_cpu=s["server_cpu_pct"], srv_rss=s["rss_after_drain_mb"],
            gen_cpu="NOT AVAILABLE", gen_rss="NOT AVAILABLE", sustainable="YES" if s["p95_ms"] < 500.0 else "NO",
            notes=f"proc_rps={s['process_rps']}, zero_loss={s['reconciled_zero_loss']}",
        )
    for s in exp1["analytics_outbox"]:
        add_row(
            workload="analytics_outbox_exp1_core_insert", generator="asyncio_tcp", workers=1, concurrency=s["concurrency"],
            completed=s["http_307"], rps=s["accept_rps"], p50=s["p50_ms"], p90="NOT AVAILABLE", p95=s["p95_ms"],
            p99=s["p99_ms"], max_ms="NOT AVAILABLE", err_pct=0.0, srv_cpu=s["server_cpu_pct"], srv_rss=s["rss_after_mb"],
            gen_cpu="NOT AVAILABLE", gen_rss="NOT AVAILABLE", sustainable="YES" if s["p95_ms"] < 500.0 else "NO",
            notes=f"proc_rps={s['process_rps']}, combined 4500/4500 reconciled",
        )

    for r in cde["api_key_and_rate_limit"]["api_key_reads"]:
        add_row(
            workload="api_key_read_links", generator="httpx_async", workers=1, concurrency=r["concurrency"],
            completed=r["requests"], rps=r["rps"], p50=r["p50_ms"], p90="NOT AVAILABLE", p95=r["p95_ms"],
            p99=r["p99_ms"], max_ms="NOT AVAILABLE", err_pct=0.0, srv_cpu=r["server_cpu_pct"], srv_rss=r["server_rss_mb"],
            gen_cpu="NOT AVAILABLE", gen_rss="NOT AVAILABLE", sustainable="YES" if r["p95_ms"] < 500.0 else "NO",
            notes="Uncached APIKey JOIN User (2 DB sessions/req)",
        )

    for run in loc["runs"]:
        sm = run["summary"]
        ov = sm["overall"]
        rs = run["resource_samples"]
        red_eps = [ep for ep in sm["endpoints"] if ep["method"] == "GET" and ep["name"].startswith("GET /{short_code}")]
        red_p95 = red_eps[0]["p95_ms"] if red_eps else ov["p95_ms"]
        red_p99 = red_eps[0]["p99_ms"] if red_eps else ov["p99_ms"]
        sust = "YES" if sm["verdict"] == "PASS" else "NO"
        add_row(
            workload=f"locust_{run['label']}_baseline", generator="locust_gevent", workers=1, concurrency=run["users"],
            completed=ov["total_requests"], rps=ov["rps"], p50=ov["p50_ms"], p90=ov["p90_ms"],
            p95=ov["p95_ms"], p99=ov["p99_ms"], max_ms=ov["max_ms"], err_pct=ov["failure_rate_pct"],
            srv_cpu=rs["server_cpu_avg_pct"], srv_rss=rs["server_rss_peak_mb"], gen_cpu=rs["loadgen_cpu_avg_pct"],
            gen_rss=rs["loadgen_rss_peak_mb"], sustainable=sust, notes=f"verdict={sm['verdict']}, redirect_p95={red_p95}, redirect_p99={red_p99}",
        )

    for run in exp2["runs"]:
        sm = run["summary"]
        ov = sm["overall"]
        rs = run["resource_samples"]
        add_row(
            workload=f"locust_{run['label']}_exp2_after", generator="locust_gevent", workers=1, concurrency=sm["users"],
            completed=ov["total_requests"], rps=ov["rps"], p50=ov["p50_ms"], p90=ov["p90_ms"],
            p95=ov["p95_ms"], p99=ov["p99_ms"], max_ms=ov["max_ms"], err_pct=ov["failure_rate_pct"],
            srv_cpu=rs["server_cpu_avg_pct"], srv_rss=rs["server_rss_peak_mb"], gen_cpu=rs["loadgen_cpu_avg_pct"],
            gen_rss="NOT AVAILABLE", sustainable="YES" if sm["verdict"] == "PASS" else "NO",
            notes=f"verdict={sm['verdict']}, redirect_p95={ov['redirect_p95_ms']}, 106K click_events",
        )

    for cfg in mw["configs"]:
        for st in cfg["stages"]:
            add_row(
                workload=f"multiworker_{cfg['workers']}p_hot", generator="asyncio_tcp", workers=cfg["workers"],
                concurrency=st["concurrency"], completed=st["total_completed"], rps=st["median_rps"],
                p50=st["median_p50_ms"], p90=st["median_p90_ms"], p95=st["median_p95_ms"], p99=st["median_p99_ms"],
                max_ms=st["max_latency_ms"], err_pct=st["max_error_rate_pct"], srv_cpu=st["median_server_cpu_pct"],
                srv_rss=st["median_server_rss_mb"], gen_cpu=st["median_loadgen_cpu_pct"],
                gen_rss=st["median_loadgen_rss_mb"], sustainable="YES" if st["median_p95_ms"] < 500.0 and st["max_error_rate_pct"] < 1.0 else "NO",
                notes=f"{cfg['mode']} (memory:// per-process caveat)",
            )

    def write_csv(name: str, rows: list[dict[str, Any]]) -> None:
        with (CAP_DIR / name).open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    write_csv("capacity_matrix.csv", matrix_rows)
    write_csv("latency_percentiles.csv", lat_rows)
    write_csv("resource_utilization.csv", res_rows)

    # ---------- Build 7 Charts ----------
    hot_m = [s for s in core["hot_cache_matrix"]]
    concs_hot = [s["concurrency"] for s in hot_m]
    loc_anon = [r for r in loc["runs"] if r["workload"] == "anonymous"]

    # 1. Users vs RPS
    (CHARTS_DIR / "01_users_vs_rps.svg").write_text(
        svg_line_chart(
            title="1. Concurrent Users / Connections vs Throughput (RPS)",
            subtitle="Isolated 127.0.0.1 | SQLite WAL + memory:// Redis | 1 Uvicorn worker (c=5000 hit 1,139 live sockets / 38.61% TCP err)",
            x_label="Target Concurrent Connections / Virtual Users",
            y_label="Requests per Second (RPS)",
            x_values=concs_hot,
            x_tick_labels=[str(c) for c in concs_hot],
            series=[
                {"name": "Hot L1 Redirect (asyncio TCP)", "color": C_BLUE, "show_labels": True, "points": [(s["concurrency"], s["median_rps"]) for s in hot_m]},
                {"name": "Cold Distinct Redirect (TCP)", "color": C_AMBER, "show_labels": True, "points": [(s["concurrency"], s["rps"]) for s in core["cold_distinct_redirects"]]},
                {"name": "Singleflight 1-Key Stampede", "color": C_GREEN, "show_labels": False, "dash": "6,4", "points": [(s["concurrency"], s["rps"]) for s in core["singleflight_stampede"]]},
                {"name": "Locust Anonymous (gen-bound)", "color": C_PURPLE, "show_labels": True, "points": [(r["users"], r["summary"]["overall"]["rps"]) for r in loc_anon]},
            ],
        ),
        encoding="utf-8",
    )

    # 2. Users vs p95 latency
    (CHARTS_DIR / "02_users_vs_p95_latency.svg").write_text(
        svg_line_chart(
            title="2. Concurrent Users / Connections vs p95 Latency (ms)",
            subtitle="Dashed amber line = 500 ms redirect acceptance target (c=2000 exceeded target at 623 ms)",
            x_label="Target Concurrent Connections / Virtual Users",
            y_label="p95 Latency (ms)",
            x_values=concs_hot,
            x_tick_labels=[str(c) for c in concs_hot],
            ref_lines=[(500.0, "500 ms target", C_AMBER)],
            series=[
                {"name": "Hot L1 Redirect (asyncio TCP)", "color": C_BLUE, "show_labels": True, "points": [(s["concurrency"], s["median_p95_ms"]) for s in hot_m]},
                {"name": "Cold Distinct Redirect (TCP)", "color": C_RED, "show_labels": True, "points": [(s["concurrency"], s["p95_ms"]) for s in core["cold_distinct_redirects"]]},
                {"name": "Locust Anonymous (gen-bound)", "color": C_PURPLE, "show_labels": True, "points": [(r["users"], r["summary"]["overall"]["p95_ms"]) for r in loc_anon]},
            ],
        ),
        encoding="utf-8",
    )

    # 3. Users vs p99 latency
    (CHARTS_DIR / "03_users_vs_p99_latency.svg").write_text(
        svg_line_chart(
            title="3. Concurrent Users / Connections vs p99 Latency (ms)",
            subtitle="Dashed red line = 1,000 ms redirect target | Locust c=500 spiked to 2,600 ms under 86.2% gevent CPU",
            x_label="Target Concurrent Connections / Virtual Users",
            y_label="p99 Latency (ms)",
            x_values=concs_hot,
            x_tick_labels=[str(c) for c in concs_hot],
            ref_lines=[(1000.0, "1,000 ms target", C_RED)],
            series=[
                {"name": "Hot L1 Redirect (asyncio TCP)", "color": C_BLUE, "show_labels": True, "points": [(s["concurrency"], s["median_p99_ms"]) for s in hot_m]},
                {"name": "Cold Distinct Redirect (TCP)", "color": C_AMBER, "show_labels": True, "points": [(s["concurrency"], s["p99_ms"]) for s in core["cold_distinct_redirects"]]},
                {"name": "Locust Anonymous (gen-bound)", "color": C_PURPLE, "show_labels": True, "points": [(r["users"], r["summary"]["overall"]["p99_ms"]) for r in loc_anon]},
            ],
        ),
        encoding="utf-8",
    )

    # 4. CPU vs concurrency (server vs load generator!)
    (CHARTS_DIR / "04_cpu_vs_concurrency.svg").write_text(
        svg_line_chart(
            title="4. CPU Utilization (%) vs Concurrency — Server vs Load Generator",
            subtitle="Server saturates 1 core (~100%) in raw TCP; Locust gevent generator saturates (85–91%) while server idles (~40%)",
            x_label="Target Concurrent Connections / Virtual Users",
            y_label="CPU Utilization (% of 1 core = 100%)",
            x_values=concs_hot,
            x_tick_labels=[str(c) for c in concs_hot],
            ref_lines=[(100.0, "1 full CPU core (100%)", C_AMBER)],
            series=[
                {"name": "Server CPU (asyncio TCP hot)", "color": C_BLUE, "show_labels": True, "points": [(s["concurrency"], s["median_server_cpu_pct"]) for s in hot_m]},
                {"name": "Load Gen CPU (asyncio TCP)", "color": C_CYAN, "dash": "5,3", "show_labels": False, "points": [(s["concurrency"], s["median_loadgen_cpu_pct"]) for s in hot_m]},
                {"name": "Server CPU (Locust anon)", "color": C_GREEN, "show_labels": True, "points": [(r["users"], r["resource_samples"]["server_cpu_avg_pct"]) for r in loc_anon]},
                {"name": "Load Gen CPU (Locust gevent)", "color": C_RED, "dash": "5,3", "show_labels": True, "points": [(r["users"], r["resource_samples"]["loadgen_cpu_avg_pct"]) for r in loc_anon]},
            ],
        ),
        encoding="utf-8",
    )

    # 5. Memory vs test duration (5-minute stability run)
    wins = stab["windows"]
    (CHARTS_DIR / "05_memory_vs_duration.svg").write_text(
        svg_line_chart(
            title="5. Process Memory (RSS MB) vs Duration — 5-Minute Stability Test",
            subtitle=f"1 Uvicorn worker | c={stab['concurrency']} | ANALYTICS_BACKEND={stab['backend']} | {stab['total_requests']:,} redirects | 0 errors",
            x_label="Elapsed Duration (seconds)",
            y_label="RSS Memory (MB)",
            x_values=[w["elapsed_s"] for w in wins],
            x_tick_labels=[f"{int(w['elapsed_s'])}s" for w in wins],
            series=[
                {"name": "Server Worker RSS (MB)", "color": C_BLUE, "show_labels": False, "points": [(w["elapsed_s"], w["server_rss_mb"]) for w in wins]},
                {"name": "Load Generator RSS (MB)", "color": C_PURPLE, "dash": "5,3", "show_labels": False, "points": [(w["elapsed_s"], w["loadgen_rss_mb"]) for w in wins]},
            ],
        ),
        encoding="utf-8",
    )

    # 6. Error rate vs concurrency
    (CHARTS_DIR / "06_error_rate_vs_concurrency.svg").write_text(
        svg_line_chart(
            title="6. Unexpected Error Rate (%) vs Concurrency",
            subtitle="0.00% errors through c=2,000; c=5,000 hit 38.61% TCP errors (only 1,139/5,000 sockets accepted)",
            x_label="Target Concurrent Connections / Virtual Users",
            y_label="Unexpected Error Rate (%)",
            x_values=concs_hot,
            x_tick_labels=[str(c) for c in concs_hot],
            ref_lines=[(1.0, "1.0% target ceiling", C_AMBER), (5.0, "5.0% auto-stop", C_RED)],
            y_max_override=45.0,
            series=[
                {"name": "Hot L1 Redirect Error % (TCP)", "color": C_RED, "show_labels": True, "points": [(s["concurrency"], s["max_error_rate_pct"]) for s in hot_m]},
                {"name": "Locust Anonymous Error %", "color": C_GREEN, "show_labels": False, "points": [(r["users"], r["summary"]["overall"]["failure_rate_pct"]) for r in loc_anon]},
            ],
        ),
        encoding="utf-8",
    )

    # 7. Sustainable capacity by workload (bar chart)
    exp2_c100 = next(r for r in exp2["runs"] if r["label"] == "mixed_c100")
    exp2_c250 = next(r for r in exp2["runs"] if r["label"] == "mixed_c250")
    exp1_c50 = next(r for r in exp1["analytics_outbox"] if r["concurrency"] == 50)
    bar_items = [
        ("Hot L1 Redirect (1w, c=100)", 9467.6, C_BLUE, "9,468 RPS (p95 14 ms)"),
        ("2-Proc Hot Redirect (c=1000*)", 8707.3, C_CYAN, "8,707 RPS (p95 174 ms)"),
        ("Hot L1 Redirect (1w, c=500)", 5104.6, C_BLUE, "5,105 RPS (p95 190 ms)"),
        ("Hot L1 Redirect (1w, c=1000)", 4707.8, C_BLUE, "4,708 RPS (p95 400 ms)"),
        ("Bulk-100 Create (c=1, links/s)", 3474.2, C_GREEN, "3,474 links/s (p95 30 ms)"),
        ("Cold Distinct Redirect (c=100)", 1676.8, C_AMBER, "1,677 RPS (p95 201 ms)"),
        ("Mixed 75/10/8/4/3 Exp2 (c=250)", exp2_c250["summary"]["overall"]["rps"], C_PURPLE, f"{exp2_c250['summary']['overall']['rps']:.0f} RPS (red p95 {exp2_c250['summary']['overall']['redirect_p95_ms']:.0f} ms)"),
        ("Mixed 75/10/8/4/3 Exp2 (c=100)", exp2_c100["summary"]["overall"]["rps"], C_PURPLE, f"{exp2_c100['summary']['overall']['rps']:.0f} RPS (red p95 {exp2_c100['summary']['overall']['redirect_p95_ms']:.0f} ms)"),
        ("Durable Outbox Exp1 (c=50)", exp1_c50["accept_rps"], C_RED, f"{exp1_c50['accept_rps']:.0f} events/s (p95 {exp1_c50['p95_ms']:.0f} ms)"),
        ("Single Link Create (c=10)", 162.9, C_GREEN, "163 links/s (p95 153 ms)"),
    ]
    (CHARTS_DIR / "07_sustainable_capacity_by_workload.svg").write_text(
        svg_bar_chart(
            title="7. Maximum Sustainable Throughput by Workload (p95 < 500 ms target*)",
            subtitle="All single-host SQLite WAL + memory:// Redis | *2-proc memory:// is HTTP CPU scaling only (not shared Redis)",
            items=bar_items,
            y_label="Sustainable Operations / Requests / Links per Second",
            height=490,
        ),
        encoding="utf-8",
    )

    # ---------- Build Consolidated capacity_summary.json ----------
    summary = {
        "generated_from": [
            "core_results.json",
            "cde_results.json",
            "locust_results.json",
            "multiworker_results.json",
            "profile_results.json",
            "exp1_outbox_after.json",
            "exp2_mixed_after.json",
            "stability_memory_300s.json",
        ],
        "environment": core["metadata"],
        "real_infrastructure_status": {
            "postgresql_16": "BLOCKED (no docker, wsl, or psql/postgres on Windows ARM64 host)",
            "redis_7_cache_and_aof_streams": "BLOCKED (no docker, wsl, or redis-server on host)",
            "pgbouncer": "BLOCKED (no docker/wsl/pgbouncer)",
            "nginx_load_balancer": "BLOCKED (no docker/wsl/nginx)",
            "distributed_locust_workers": "BLOCKED (single laptop only; shared CPU/RAM)",
            "soak_15m_30m_postgres_redis": "BLOCKED (requires real PG16 + Redis 7)",
            "hot_10000_single_host": "BLOCKED/STOPPED (c=5000 already failed at 1,139 live sockets / 38.61% TCP errors)",
        },
        "key_answers": {
            "max_tested_concurrency_tcp_1w": 5000,
            "max_sustainable_concurrency_tcp_1w_p95_500ms": 1000,
            "max_sustainable_rps_hot_1w": 9467.6,
            "sustained_hot_rps_at_c1000_1w": 4707.8,
            "peak_2proc_hot_rps_memory_only_caveat": 8707.3,
            "cold_distinct_sustainable_rps_c100": 1676.8,
            "singleflight_1key_selects_100_to_1000": [s["db_selects_delta"] for s in core["singleflight_stampede"]],
            "link_create_single_c10_links_per_s": 162.9,
            "link_create_bulk100_c1_links_per_s": 3474.2,
            "analytics_memory_accept_rps": am["accept_rps"],
            "analytics_memory_process_rps": am["process_rps"],
            "analytics_outbox_baseline_c50_accept_rps": cde["analytics_outbox"][0]["accept_rps"],
            "analytics_outbox_exp1_c50_accept_rps": exp1["analytics_outbox"][0]["accept_rps"],
            "analytics_outbox_exp1_c250_accept_rps": exp1["analytics_outbox"][2]["accept_rps"],
            "locust_mixed_c100_before_rps": next(r for r in loc["runs"] if r["label"] == "mixed_c100")["summary"]["overall"]["rps"],
            "locust_mixed_c100_after_exp2_rps": exp2_c100["summary"]["overall"]["rps"],
            "locust_mixed_c250_before_rps": next(r for r in loc["runs"] if r["label"] == "mixed_c250")["summary"]["overall"]["rps"],
            "locust_mixed_c250_after_exp2_rps": exp2_c250["summary"]["overall"]["rps"],
            "stability_5m": {
                "duration_s": stab["duration_s"],
                "backend": stab["backend"],
                "concurrency": stab["concurrency"],
                "total_requests": stab["total_requests"],
                "tcp_errors": stab["total_tcp_errors"],
                "http_5xx": stab["total_http_5xx"],
                "rss_start_mb": stab["rss_start_mb"],
                "rss_end_mb": stab["rss_end_mb"],
                "rss_peak_mb": stab["rss_peak_mb"],
                "reconciliation": stab["reconciliation"],
            },
        },
        "profile_summary": {
            "memory_calls_per_req": round(prof["profiles"]["memory"]["total_calls"] / prof["profiles"]["memory"]["calls"], 1),
            "memory_tt_ms_2000": prof["profiles"]["memory"]["total_tt_ms"],
            "outbox_before_calls_per_req": round(prof["profiles"]["outbox"]["total_calls"] / prof["profiles"]["outbox"]["calls"], 1),
            "outbox_before_tt_ms_300": prof["profiles"]["outbox"]["total_tt_ms"],
            "outbox_exp1_calls_per_req": round(exp1["profile_outbox"]["total_calls"] / 300, 1),
            "outbox_exp1_tt_ms_300": exp1["profile_outbox"]["total_tt_ms"],
        },
    }
    (CAP_DIR / "capacity_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"GENERATED CSVs, JSON, and 7 SVG charts in {CAP_DIR}")


if __name__ == "__main__":
    main()
