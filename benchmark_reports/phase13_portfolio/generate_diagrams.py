"""Generate clean SVG architecture diagram & verified benchmark summary chart for Phase 13."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from xml.sax.saxutils import escape

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent / "diagrams"
CAP_CSV = REPO_ROOT / "benchmark_reports" / "capacity" / "capacity_matrix.csv"
REL_JSON = REPO_ROOT / "benchmark_reports" / "reliability" / "reliability_results.json"
FONT = 'font-family="Segoe UI,Arial,sans-serif"'


def _box(x: int, y: int, w: int, h: int, title: str, sub: str, fill: str, stroke: str) -> str:
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>'
        f'<text x="{x + w // 2}" y="{y + 24}" text-anchor="middle" {FONT} '
        f'font-size="13" font-weight="700" fill="#0f172a">{escape(title)}</text>'
        f'<text x="{x + w // 2}" y="{y + 42}" text-anchor="middle" {FONT} '
        f'font-size="10.5" fill="#334155">{escape(sub)}</text>'
    )


def _arrow(x1: int, y1: int, x2: int, y2: int, color: str = "#475569") -> str:
    return (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
        f'stroke-width="1.8" marker-end="url(#arr)"/>'
    )


def _architecture_svg() -> str:
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="940" height="470" viewBox="0 0 940 470">',
        '<defs><marker id="arr" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">'
        '<path d="M0,0 L0,6 L8,3 z" fill="#475569"/></marker></defs>',
        '<rect width="940" height="470" fill="#f8fafc"/>',
        f'<text x="28" y="34" {FONT} font-size="18" font-weight="700" fill="#0f172a">'
        "Stub URL Shortener — Target Multi-Service Architecture</text>",
        f'<text x="28" y="54" {FONT} font-size="12" fill="#475569">'
        "Configured in docker-compose.yml (STRICT_INFRA_MODE=true; live PG16/Redis 7 execution pending Docker/WSL2)"
        "</text>",
        _box(28, 170, 130, 62, "Clients", "Browser / API / CLI", "#e2e8f0", "#475569"),
        _box(200, 170, 145, 62, "Nginx 1.27", "least_conn + /metrics ACL", "#dbeafe", "#2563eb"),
        _box(390, 110, 185, 76, "FastAPI API (x2x4w)", "FastRedirectASGI + L1 LRU", "#dcfce7", "#16a34a"),
        _box(390, 225, 185, 68, "Analytics Workers (x2)", "Streams + Outbox Fallback", "#dcfce7", "#16a34a"),
        _box(390, 325, 185, 60, "Cleanup Worker", "Leader-locked expiry", "#f1f5f9", "#64748b"),
        _box(635, 75, 170, 64, "Redis 7 Cache", "allkeys-lru + Pub/Sub", "#fee2e2", "#dc2626"),
        _box(635, 165, 170, 64, "Redis 7 Streams", "noeviction + AOF everysec", "#ffedd5", "#ea580c"),
        _box(635, 255, 170, 64, "PgBouncer 1.22.1", "tx pool=60, NullPool", "#ede9fe", "#7c3aed"),
        _box(635, 345, 170, 64, "PostgreSQL 16", "max_conn=200 + Outbox", "#e0e7ff", "#4338ca"),
        _box(825, 110, 95, 140, "Prom +", "Grafana", "#fef9c3", "#ca8a04"),
        _arrow(158, 201, 200, 201),
        _arrow(345, 185, 390, 148),
        _arrow(575, 130, 635, 108),
        _arrow(575, 158, 635, 195),
        _arrow(575, 172, 635, 275),
        _arrow(635, 205, 575, 248),
        _arrow(575, 265, 635, 285),
        _arrow(575, 355, 635, 298),
        _arrow(720, 319, 720, 345),
        _arrow(575, 148, 825, 160, "#ca8a04"),
        _arrow(805, 107, 825, 130, "#ca8a04"),
        f'<text x="28" y="446" {FONT} font-size="11" fill="#64748b">'
        "One-shot migrate service runs alembic upgrade head directly against PG16 before API/workers start."
        "</text></svg>",
    ]
    return "".join(parts)


def _summary_chart_svg() -> str:
    with CAP_CSV.open("r", encoding="utf-8") as fh:
        cap_rows = list(csv.DictReader(fh))
    rel = json.loads(REL_JSON.read_text(encoding="utf-8"))
    exp4_250 = next(r["accept_rps"] for r in rel["exp4_outbox_precompiled"] if r["concurrency"] == 250)

    def _get(wl: str, c: str) -> float:
        for r in cap_rows:
            if r["workload"] == wl and r["concurrency"] == c:
                return float(r["rps"])
        return 0.0

    bars = [
        ("Hot L1 TCP c=100 (1w)", _get("redirect_hot_l1", "100"), "#0284c7"),
        ("Multi-proc Hot c=1000 (2p)", _get("multiworker_2p_hot", "1000"), "#0369a1"),
        ("Hot L1 TCP c=1000 (1w)", _get("redirect_hot_l1", "1000"), "#0ea5e9"),
        ("Bulk-100 Create (links/s)", _get("link_create_bulk100", "1"), "#7c3aed"),
        ("Locust Anon c=100 (gen cap)", _get("locust_anon_c100_baseline", "100"), "#d97706"),
        ("Cold Distinct c=100 (1w)", _get("redirect_cold_distinct", "100"), "#4f46e5"),
        ("Outbox Exp4 c=250 (acc/s)", float(exp4_250), "#16a34a"),
        ("Locust Mixed c=250 (Exp2)", _get("locust_mixed_c250_exp2_after", "250"), "#15803d"),
        ("Locust Mixed c=250 (before)", _get("locust_mixed_c250_baseline", "250"), "#dc2626"),
    ]
    max_v = max(1.0, max(v for _, v, _ in bars))
    rows = []
    for i, (lbl, val, col) in enumerate(bars):
        y = 76 + i * 36
        w = int((val / max_v) * 410)
        rows.append(
            f'<text x="24" y="{y + 18}" {FONT} font-size="12" fill="#1e293b">{escape(lbl)}</text>'
            f'<rect x="235" y="{y}" width="410" height="23" rx="3" fill="#e2e8f0"/>'
            f'<rect x="235" y="{y}" width="{w}" height="23" rx="3" fill="{col}"/>'
            f'<text x="655" y="{y + 16}" {FONT} font-size="12" font-weight="600" fill="#0f172a">'
            f"{val:,.1f}</text>"
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="760" height="430" viewBox="0 0 760 430">'
        '<rect width="760" height="430" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Verified Portfolio Benchmarks (SQLite WAL + memory:// Testbed)</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "Windows 11 ARM64, Snapdragon X (8c / 15.61 GB) — NOT PostgreSQL 16 / Redis 7 measurements</text>"
        + "".join(rows)
        + f'<text x="24" y="410" {FONT} font-size="11" fill="#64748b">'
        "Source: capacity_matrix.csv &amp; reliability_results.json (zero fabricated PG16/Redis 7 numbers)</text></svg>"
    )


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "architecture_overview.svg").write_text(_architecture_svg(), encoding="utf-8")
    (OUT_DIR / "verified_benchmarks_summary.svg").write_text(_summary_chart_svg(), encoding="utf-8")
    print(f"Generated SVG diagrams in {OUT_DIR}")


if __name__ == "__main__":
    main()
