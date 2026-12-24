"""Pure-Python SVG chart generator for benchmark_audit (no matplotlib required)."""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

AUDIT_DIR = Path(__file__).resolve().parent
RAW_JSON = AUDIT_DIR / "raw_logs" / "audit_results.json"
CHARTS_DIR = AUDIT_DIR / "charts"

FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _svg_open(w: int, h: int, title: str, subtitle: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<rect width="{w}" height="{h}" fill="#ffffff" rx="8" stroke="#e2e8f0"/>',
        f'<text x="36" y="34" font-family="{FONT}" font-size="18" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
        f'<text x="36" y="54" font-family="{FONT}" font-size="12" fill="#475569">{_esc(subtitle)}</text>',
    ]


def _nice_max(val: float) -> float:
    if val <= 0:
        return 10.0
    exp = math.floor(math.log10(val))
    frac = val / (10**exp)
    for step in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= step:
            return step * (10**exp)
    return 10.0 * (10**exp)


def make_single_worker_chart(results: list[dict[str, Any]]) -> None:
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        if r["stage"].startswith("s1_hot_c"):
            groups[int(r["target_vus"])].append(r)
    if not groups:
        return

    cs = sorted(groups.keys())
    w, h = 920, 420
    lines = _svg_open(
        w,
        h,
        "Single-Worker 100K Hot-Cache Sweep (3x Trials, Location-Validated)",
        "Suite A: SQLite WAL + L1 + InMemoryRedis (memory://) | Error bars = min/max across 3 trials",
    )

    # Left panel: OK RPS
    lx, ly, lw, lh = 72, 86, 370, 260
    max_rps = _nice_max(max(r["ok_rps"] for g in groups.values() for r in g) * 1.1)
    lines.append(f'<text x="{lx + lw / 2}" y="{ly - 10}" text-anchor="middle" font-family="{FONT}" font-size="13" font-weight="600" fill="#1e293b">Valid Throughput (ok_rps)</text>')
    for i in range(6):
        y = ly + lh - (i / 5) * lh
        v = (i / 5) * max_rps
        lines.append(f'<line x1="{lx}" y1="{y:.1f}" x2="{lx + lw}" y2="{y:.1f}" stroke="#e2e8f0"/>')
        lines.append(f'<text x="{lx - 8}" y="{y + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{v:,.0f}</text>')

    bw = lw / len(cs)
    for idx, c in enumerate(cs):
        vals = [r["ok_rps"] for r in groups[c]]
        mean_v, min_v, max_v = statistics.fmean(vals), min(vals), max(vals)
        bx = lx + idx * bw + bw * 0.18
        rect_w = bw * 0.64
        bh = (mean_v / max_rps) * lh
        by = ly + lh - bh
        lines.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{rect_w:.1f}" height="{bh:.1f}" fill="#2563eb" rx="3" opacity="0.88"/>')
        cx = bx + rect_w / 2
        y_min = ly + lh - (min_v / max_rps) * lh
        y_max = ly + lh - (max_v / max_rps) * lh
        lines.append(f'<line x1="{cx:.1f}" y1="{y_min:.1f}" x2="{cx:.1f}" y2="{y_max:.1f}" stroke="#0f172a" stroke-width="1.6"/>')
        lines.append(f'<line x1="{cx - 5:.1f}" y1="{y_min:.1f}" x2="{cx + 5:.1f}" y2="{y_min:.1f}" stroke="#0f172a" stroke-width="1.6"/>')
        lines.append(f'<line x1="{cx - 5:.1f}" y1="{y_max:.1f}" x2="{cx + 5:.1f}" y2="{y_max:.1f}" stroke="#0f172a" stroke-width="1.6"/>')
        lines.append(f'<text x="{cx:.1f}" y="{y_max - 6:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9" fill="#0f172a">{mean_v:,.0f}</text>')
        lines.append(f'<text x="{cx:.1f}" y="{ly + lh + 16}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{c}</text>')
    lines.append(f'<text x="{lx + lw / 2}" y="{ly + lh + 34}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="#475569">Target Virtual Users (VUs)</text>')

    # Right panel: Latency p50 / p95 / p99
    rx, ry, rw, rh = 515, 86, 370, 260
    max_lat = _nice_max(max(r["p99_ms"] for g in groups.values() for r in g) * 1.05)
    lines.append(f'<text x="{rx + rw / 2}" y="{ry - 10}" text-anchor="middle" font-family="{FONT}" font-size="13" font-weight="600" fill="#1e293b">Mean Latency Percentiles (ms)</text>')
    for i in range(6):
        y = ry + rh - (i / 5) * rh
        v = (i / 5) * max_lat
        lines.append(f'<line x1="{rx}" y1="{y:.1f}" x2="{rx + rw}" y2="{y:.1f}" stroke="#e2e8f0"/>')
        lines.append(f'<text x="{rx - 8}" y="{y + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{v:,.0f}</text>')

    for key, color, label in (("p50_ms", "#16a34a", "p50"), ("p95_ms", "#f59e0b", "p95"), ("p99_ms", "#dc2626", "p99")):
        pts = []
        for idx, c in enumerate(cs):
            px = rx + (idx + 0.5) * (rw / len(cs))
            mv = statistics.fmean(r[key] for r in groups[c])
            py = ry + rh - (mv / max_lat) * rh
            pts.append((px, py, mv))
        d = " ".join(f"{px:.1f},{py:.1f}" for px, py, _ in pts)
        lines.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.4" points="{d}"/>')
        for px, py, _ in pts:
            lines.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="{color}"/>')

    for idx, c in enumerate(cs):
        px = rx + (idx + 0.5) * (rw / len(cs))
        lines.append(f'<text x="{px:.1f}" y="{ry + rh + 16}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{c}</text>')
    lines.append(f'<text x="{rx + rw / 2}" y="{ry + rh + 34}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="#475569">Target Virtual Users (VUs)</text>')

    # Legend
    lx_leg = rx + 10
    for i, (color, label) in enumerate((("#16a34a", "p50"), ("#f59e0b", "p95"), ("#dc2626", "p99"))):
        xx = lx_leg + i * 70
        lines.append(f'<rect x="{xx}" y="{ry + 6}" width="12" height="4" fill="{color}"/>')
        lines.append(f'<text x="{xx + 16}" y="{ry + 12}" font-family="{FONT}" font-size="10" fill="#334155">{label}</text>')

    lines.append(f'<text x="36" y="{h - 14}" font-family="{FONT}" font-size="10" fill="#64748b">Source: benchmark_audit/raw_logs/audit_results.json (independent audit, no mock redirects, Location validated).</text>')
    lines.append("</svg>")
    (CHARTS_DIR / "single_worker_rps_latency.svg").write_text("\n".join(lines), encoding="utf-8")


def make_workload_chart(results: list[dict[str, Any]]) -> None:
    by_stage = {r["stage"]: r for r in results}
    hot200 = [r for r in results if r["stage"].startswith("s1_hot_c200_")]
    items: list[tuple[str, float, str]] = []
    if hot200:
        items.append(("Hot Zipf Top-1K (c=200, 3x mean)", statistics.fmean(r["ok_rps"] for r in hot200), f"{statistics.fmean(r['cache_hit_pct'] for r in hot200):.1f}% hit"))
    for key, label in (
        ("w_cold_zipf_10k_c200", "Cold Zipf 10K (c=200, prewarm=0)"),
        ("w_zipf_all_100k_c200", "Zipf All 100K (c=200, prewarm=0)"),
        ("w_random_all_100k_c200", "Uniform Random 100K (c=200)"),
        ("w_mixed_rl_on_c200", "Mixed + RL ON (c=200)"),
        ("w_create_single_c25", "Create Single POST (c=25)"),
        ("w_create_bulk100_c10", "Create Bulk-100 req/s (c=10)"),
    ):
        if key in by_stage:
            r = by_stage[key]
            note = f"{r['cache_hit_pct']:.1f}% hit" if "create" not in key else f"p95={r['p95_ms']:.0f}ms"
            items.append((label, r["ok_rps"], note))
    if not items:
        return

    w, h = 920, 120 + len(items) * 44
    lines = _svg_open(
        w,
        h,
        "Throughput Across Six Distinct Workloads (100K Records)",
        "Demonstrates sharp gap between prewarmed top-1K hot cache vs. random 100K, mixed, and write workloads",
    )
    max_v = _nice_max(max(v for _, v, _ in items) * 1.15)
    bx0, bw_max = 270, 500
    for i, (label, val, note) in enumerate(items):
        y = 84 + i * 44
        bar_w = max(2.0, (val / max_v) * bw_max)
        color = "#2563eb" if "Hot" in label else ("#0891b2" if "Zipf" in label else ("#7c3aed" if "Random" in label else ("#d97706" if "Mixed" in label else "#475569")))
        lines.append(f'<text x="{bx0 - 12}" y="{y + 18}" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="#1e293b">{_esc(label)}</text>')
        lines.append(f'<rect x="{bx0}" y="{y + 4}" width="{bar_w:.1f}" height="22" rx="3" fill="{color}" opacity="0.9"/>')
        lines.append(f'<text x="{bx0 + bar_w + 8:.1f}" y="{y + 19}" font-family="{FONT}" font-size="11" font-weight="600" fill="#0f172a">{val:,.1f} RPS ({_esc(note)})</text>')
    lines.append(f'<text x="36" y="{h - 14}" font-family="{FONT}" font-size="10" fill="#64748b">Source: benchmark_audit/raw_logs/audit_results.json | Bulk-100 creates 100 links per HTTP 201 request.</text>')
    lines.append("</svg>")
    (CHARTS_DIR / "workload_comparison.svg").write_text("\n".join(lines), encoding="utf-8")


def make_scaling_chart(results: list[dict[str, Any]]) -> None:
    buckets: dict[tuple[str, int], list[float]] = defaultdict(list)
    for r in results:
        st = r["stage"]
        if st.startswith("scale_"):
            parts = st.split("_")
            cfg = parts[1]  # 1w, 2w, 4w, 4p
            c = int(parts[2][1:])
            buckets[(cfg, c)].append(r["ok_rps"])
    if not buckets:
        return

    configs = [("1w", "#64748b", "1 Uvicorn Worker"), ("2w", "#0284c7", "2 Uvicorn Workers"), ("4w", "#d97706", "4 Uvicorn Workers"), ("4p", "#16a34a", "4 Indep. Procs")]
    cs = [400, 1000]
    w, h = 920, 410
    lines = _svg_open(
        w,
        h,
        "Scaling Comparison: 1w / 2w / 4w Uvicorn vs. 4 Independent Processes",
        "Identical hot-cache workload (3x trials) | Scaling efficiency = (T_N / T_1) / N",
    )
    max_v = _nice_max(max(statistics.fmean(buckets[(k, c)]) for k, _, _ in configs for c in cs if (k, c) in buckets) * 1.18)
    x0, y0, pw, ph = 84, 96, 780, 235
    for i in range(6):
        y = y0 + ph - (i / 5) * ph
        v = (i / 5) * max_v
        lines.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" stroke="#e2e8f0"/>')
        lines.append(f'<text x="{x0 - 10}" y="{y + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{v:,.0f}</text>')

    group_w = pw / len(cs)
    for gi, c in enumerate(cs):
        base1 = statistics.fmean(buckets[("1w", c)]) if ("1w", c) in buckets else 0.0
        for ci, (key, color, _) in enumerate(configs):
            if (key, c) not in buckets:
                continue
            vals = buckets[(key, c)]
            mv = statistics.fmean(vals)
            bx = x0 + gi * group_w + 55 + ci * 72
            bh = (mv / max_v) * ph
            by = y0 + ph - bh
            lines.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="54" height="{bh:.1f}" fill="{color}" rx="3" opacity="0.9"/>')
            lines.append(f'<text x="{bx + 27:.1f}" y="{by - 16:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10" font-weight="600" fill="#0f172a">{mv:,.0f}</text>')
            if base1 > 0 and key != "1w":
                n_w = int(key[0])
                eff = (mv / base1) / n_w * 100.0
                lines.append(f'<text x="{bx + 27:.1f}" y="{by - 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9" fill="#475569">eff {eff:.0f}%</text>')
            lines.append(f'<text x="{bx + 27:.1f}" y="{y0 + ph + 15}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{key}</text>')
        lines.append(f'<text x="{x0 + gi * group_w + group_w / 2:.1f}" y="{y0 + ph + 34}" text-anchor="middle" font-family="{FONT}" font-size="12" font-weight="600" fill="#1e293b">Concurrency = {c} VUs</text>')

    for i, (_, color, label) in enumerate(configs):
        lx = x0 + i * 190
        lines.append(f'<rect x="{lx}" y="68" width="12" height="12" fill="{color}" rx="2"/>')
        lines.append(f'<text x="{lx + 18}" y="78" font-family="{FONT}" font-size="11" fill="#334155">{_esc(label)}</text>')

    lines.append(f'<text x="36" y="{h - 14}" font-family="{FONT}" font-size="10" fill="#64748b">Note: On Windows, 2w/4w Uvicorn use SelectorEventLoop (512 FD/worker cap); 4p uses 4 independent ProactorEventLoop processes with isolated memory:// caches.</text>')
    lines.append("</svg>")
    (CHARTS_DIR / "worker_scaling.svg").write_text("\n".join(lines), encoding="utf-8")


def make_soak_chart(soak: dict[str, Any] | None) -> None:
    if not soak or not soak.get("slices"):
        return
    slices = soak["slices"]
    w, h = 920, 390
    lines = _svg_open(
        w,
        h,
        f"Sustained Soak Timeline ({soak['total_duration_s']:.0f}s @ c={soak['concurrency']} VUs)",
        "Single worker, 15s slices, hot Zipf top-1K | Tracks throughput stability and server RSS growth",
    )
    x0, y0, pw, ph = 72, 86, 780, 230
    max_rps = _nice_max(max(s["ok_rps"] for s in slices) * 1.15)
    max_rss = _nice_max(max(s["server_peak_rss_mb"] for s in slices) * 1.25)

    for i in range(6):
        y = y0 + ph - (i / 5) * ph
        lines.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" stroke="#e2e8f0"/>')
        lines.append(f'<text x="{x0 - 8}" y="{y + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#2563eb">{(i / 5) * max_rps:,.0f}</text>')
        lines.append(f'<text x="{x0 + pw + 8}" y="{y + 4:.1f}" font-family="{FONT}" font-size="10" fill="#dc2626">{(i / 5) * max_rss:,.0f} MB</text>')

    pts_rps = []
    pts_rss = []
    for i, s in enumerate(slices):
        px = x0 + (i / max(1, len(slices) - 1)) * pw
        pts_rps.append((px, y0 + ph - (s["ok_rps"] / max_rps) * ph))
        pts_rss.append((px, y0 + ph - (s["server_peak_rss_mb"] / max_rss) * ph))
        lines.append(f'<text x="{px:.1f}" y="{y0 + ph + 16}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{(i + 1) * 15}s</text>')

    lines.append(f'<polyline fill="none" stroke="#2563eb" stroke-width="2.6" points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts_rps)}"/>')
    lines.append(f'<polyline fill="none" stroke="#dc2626" stroke-width="2.2" stroke-dasharray="5,3" points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts_rss)}"/>')
    for x, y in pts_rps:
        lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="#2563eb"/>')
    for x, y in pts_rss:
        lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.0" fill="#dc2626"/>')

    lines.append(f'<rect x="{x0}" y="66" width="14" height="4" fill="#2563eb"/><text x="{x0 + 20}" y="72" font-family="{FONT}" font-size="11" fill="#334155">ok_rps (left axis)</text>')
    lines.append(f'<rect x="{x0 + 160}" y="66" width="14" height="4" fill="#dc2626"/><text x="{x0 + 180}" y="72" font-family="{FONT}" font-size="11" fill="#334155">Server Peak RSS MB (right axis)</text>')
    lines.append(
        f'<text x="36" y="{h - 14}" font-family="{FONT}" font-size="10" fill="#64748b">'
        f'DB persistence check: ok_redirects={soak["total_ok_redirects"]:,}, db_click_delta={soak.get("db_click_delta", "n/a")}, dropped={soak.get("dropped_delta", "n/a")}.'
        f'</text>'
    )
    lines.append("</svg>")
    (CHARTS_DIR / "soak_timeline.svg").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    data = json.loads(RAW_JSON.read_text(encoding="utf-8"))
    results = data["results"]
    make_single_worker_chart(results)
    make_workload_chart(results)
    make_scaling_chart(results)
    make_soak_chart(data["meta"].get("soak"))
    print("Generated charts:", [p.name for p in sorted(CHARTS_DIR.glob("*.svg"))])


if __name__ == "__main__":
    main()
