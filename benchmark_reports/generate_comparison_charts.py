"""Pure-Python SVG chart generator for benchmark_reports (baseline vs. optimized)."""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any

REPORTS_DIR = Path(__file__).resolve().parent
BASE_JSON = REPORTS_DIR / "baseline" / "audit_results.json"
OPT_JSON = REPORTS_DIR / "optimized" / "optimized_results.json"
CHARTS_DIR = REPORTS_DIR / "charts"
FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _nice_max(v: float) -> float:
    if v <= 0:
        return 10.0
    exp = math.floor(math.log10(v))
    frac = v / (10**exp)
    for step in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= step:
            return step * (10**exp)
    return 10.0 * (10**exp)


def _mean_prefix(rows: list[dict[str, Any]], prefix: str) -> float | None:
    vals = [r["ok_rps"] for r in rows if r["stage"].startswith(prefix)]
    return statistics.fmean(vals) if vals else None


def _svg_open(w: int, h: int, title: str, subtitle: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<rect width="{w}" height="{h}" fill="#ffffff" rx="8" stroke="#e2e8f0"/>',
        f'<text x="36" y="34" font-family="{FONT}" font-size="18" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
        f'<text x="36" y="54" font-family="{FONT}" font-size="12" fill="#475569">{_esc(subtitle)}</text>',
    ]


def make_before_after_chart(base_res: list[dict[str, Any]], opt_res: list[dict[str, Any]]) -> None:
    pairs = [
        ("Hot Top-1K c=200 (3x)", _mean_prefix(base_res, "s1_hot_c200_"), _mean_prefix(opt_res, "opt_s1_hot_c200_")),
        ("Hot Top-1K c=500 (3x)", _mean_prefix(base_res, "s1_hot_c500_"), _mean_prefix(opt_res, "opt_s1_hot_c500_")),
        ("Cold Zipf 10K c=200", _mean_prefix(base_res, "w_cold_zipf_10k_"), _mean_prefix(opt_res, "opt_w_cold_zipf_10k_")),
        ("Zipf All 100K c=200", _mean_prefix(base_res, "w_zipf_all_100k_"), _mean_prefix(opt_res, "opt_w_zipf_all_100k_")),
        ("Uniform 100K (L1=10K)", _mean_prefix(base_res, "w_random_all_100k_"), _mean_prefix(opt_res, "opt_w_random_all_100k_c200_l1_10k")),
        ("Mixed + RL ON c=200", _mean_prefix(base_res, "w_mixed_rl_on_"), _mean_prefix(opt_res, "opt_w_mixed_rl_on_")),
        ("4p c=2000 (3x)", _mean_prefix(base_res, "scale_4p_c2000_"), _mean_prefix(opt_res, "opt_4p_c2000_")),
    ]
    pairs = [(l, b, o) for l, b, o in pairs if b is not None and o is not None]
    if not pairs:
        return

    w, h = 940, 120 + len(pairs) * 56
    lines = _svg_open(
        w,
        h,
        "Before vs. After: Apples-to-Apples Suite A Throughput (L1=10K)",
        "SQLite WAL + memory:// fallback | Same 100K DB, Location-validated ok_rps",
    )
    max_v = _nice_max(max(max(b, o) for _, b, o in pairs) * 1.15)
    bx0, bw_max = 225, 560
    lines.append(f'<rect x="{bx0}" y="68" width="12" height="10" fill="#94a3b8" rx="2"/><text x="{bx0 + 18}" y="77" font-family="{FONT}" font-size="11" fill="#334155">Baseline</text>')
    lines.append(f'<rect x="{bx0 + 100}" y="68" width="12" height="10" fill="#2563eb" rx="2"/><text x="{bx0 + 118}" y="77" font-family="{FONT}" font-size="11" fill="#334155">Optimized</text>')

    for i, (label, bv, ov) in enumerate(pairs):
        y = 92 + i * 56
        bw1 = max(2.0, (bv / max_v) * bw_max)
        bw2 = max(2.0, (ov / max_v) * bw_max)
        delta_pct = (ov - bv) / bv * 100.0 if bv else 0.0
        sign = "+" if delta_pct >= 0 else ""
        lines.append(f'<text x="{bx0 - 12}" y="{y + 24}" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="#1e293b">{_esc(label)}</text>')
        lines.append(f'<rect x="{bx0}" y="{y + 4}" width="{bw1:.1f}" height="16" fill="#94a3b8" rx="2"/>')
        lines.append(f'<text x="{bx0 + bw1 + 6:.1f}" y="{y + 16}" font-family="{FONT}" font-size="10.5" fill="#475569">{bv:,.1f}</text>')
        lines.append(f'<rect x="{bx0}" y="{y + 23}" width="{bw2:.1f}" height="16" fill="#2563eb" rx="2"/>')
        lines.append(f'<text x="{bx0 + bw2 + 6:.1f}" y="{y + 35}" font-family="{FONT}" font-size="10.5" font-weight="600" fill="#0f172a">{ov:,.1f} ({sign}{delta_pct:.1f}%)</text>')
    lines.append("</svg>")
    (CHARTS_DIR / "before_after_rps.svg").write_text("\n".join(lines), encoding="utf-8")


def make_capacity_sweep_chart(base_res: list[dict[str, Any]], opt_res: list[dict[str, Any]]) -> None:
    by_s = {r["stage"]: r for r in opt_res}
    items = []
    b_rand = _mean_prefix(base_res, "w_random_all_100k_")
    if b_rand is not None:
        items.append(("Baseline L1=10K", b_rand, 1.84))
    for key, label in (
        ("opt_w_random_all_100k_c200_l1_10k", "Opt L1=10K"),
        ("opt_cap_50000_random100k_c200", "Opt L1=50K"),
        ("opt_cap_120000_random100k_c200", "Opt L1=120K"),
    ):
        if key in by_s:
            items.append((label, by_s[key]["ok_rps"], by_s[key]["cache_hit_pct"]))
    if len(items) < 2:
        return
    w, h = 880, 340
    lines = _svg_open(
        w,
        h,
        "Uniform Random 100K: Cache Capacity Sweep (c=200 VUs)",
        "Separates engine optimization (L1=10K) from larger L1 working-set capacity (50K / 120K)",
    )
    max_v = _nice_max(max(v for _, v, _ in items) * 1.15)
    x0, y0, pw, ph = 80, 86, 740, 200
    for i in range(6):
        y = y0 + ph - (i / 5) * ph
        lines.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" stroke="#e2e8f0"/>')
        lines.append(f'<text x="{x0 - 8}" y="{y + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{(i / 5) * max_v:,.0f}</text>')
    gw = pw / len(items)
    for idx, (label, val, hit) in enumerate(items):
        bx = x0 + idx * gw + gw * 0.22
        rw = gw * 0.56
        bh = (val / max_v) * ph
        by = y0 + ph - bh
        color = "#94a3b8" if "Baseline" in label else "#16a34a" if "120K" in label else "#0284c7" if "50K" in label else "#2563eb"
        lines.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{rw:.1f}" height="{bh:.1f}" fill="{color}" rx="3"/>')
        lines.append(f'<text x="{bx + rw / 2:.1f}" y="{by - 8:.1f}" text-anchor="middle" font-family="{FONT}" font-size="11" font-weight="600" fill="#0f172a">{val:,.1f} RPS ({hit:.1f}% hit)</text>')
        lines.append(f'<text x="{bx + rw / 2:.1f}" y="{y0 + ph + 18}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="#334155">{_esc(label)}</text>')
    lines.append("</svg>")
    (CHARTS_DIR / "cache_capacity_sweep.svg").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    base_data = json.loads(BASE_JSON.read_text(encoding="utf-8"))
    opt_data = json.loads(OPT_JSON.read_text(encoding="utf-8"))
    make_before_after_chart(base_data["results"], opt_data["results"])
    make_capacity_sweep_chart(base_data["results"], opt_data["results"])
    print("Generated charts:", [p.name for p in sorted(CHARTS_DIR.glob("*.svg"))])


if __name__ == "__main__":
    main()
