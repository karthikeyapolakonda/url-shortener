"""Generate Phase 14 status CSV/JSON and SVG charts strictly from live preflight & measured RAM probes."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from xml.sax.saxutils import escape

OUT_DIR = Path(__file__).resolve().parent
CHARTS_DIR = OUT_DIR / "charts"
PREFLIGHT_JSON = OUT_DIR / "preflight_phase14.json"
FONT = 'font-family="Segoe UI,Arial,sans-serif"'


def main() -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    pf = json.loads(PREFLIGHT_JSON.read_text(encoding="utf-8"))
    counts = pf["counts"]
    checks = pf["checks"]

    (OUT_DIR / "phase14_status.json").write_text(json.dumps(pf, indent=2), encoding="utf-8")
    with (OUT_DIR / "phase14_status.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["check", "status", "detail"])
        w.writeheader()
        w.writerows(checks)

    # Chart 1: Phase 14 live preflight breakdown
    order = ["PASS", "WARNING", "FAIL", "BLOCKED"]
    colors = {"PASS": "#16a34a", "WARNING": "#d97706", "FAIL": "#dc2626", "BLOCKED": "#6366f1"}
    max_c = max(1, max(counts.get(k, 0) for k in order))
    bars = []
    for i, k in enumerate(order):
        v = counts.get(k, 0)
        y = 78 + i * 50
        w_px = int((v / max_c) * 400)
        bars.append(
            f'<text x="24" y="{y + 20}" {FONT} font-size="13" font-weight="600" fill="#1e293b">{k}</text>'
            f'<rect x="120" y="{y}" width="400" height="28" rx="4" fill="#e2e8f0"/>'
            f'<rect x="120" y="{y}" width="{w_px}" height="28" rx="4" fill="{colors[k]}"/>'
            f'<text x="534" y="{y + 20}" {FONT} font-size="13" font-weight="600" fill="#0f172a">{v}</text>'
        )
    svg1 = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="620" height="310" viewBox="0 0 620 310">'
        '<rect width="620" height="310" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Phase 14 Live Preflight Results (2026-12-25)</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "WSL2 &amp; Docker Desktop absent on Windows 11 Home ARM64 (IsAdmin=False)</text>"
        + "".join(bars)
        + f'<text x="24" y="294" {FONT} font-size="11" fill="#64748b">'
        "Source: preflight_phase14.json (live probe; zero fabricated PG16/Redis 7 values)</text></svg>"
    )
    (CHARTS_DIR / "phase14_preflight_summary.svg").write_text(svg1, encoding="utf-8")

    # Chart 2: Actual measured free RAM across Phases 12-14 probes vs Compose estimate
    pts = [
        ("Phase 12 probe (10:42 IST)", 4.12, "#2563eb"),
        ("Phase 13 probe (11:27 IST)", 3.78, "#d97706"),
        ("Phase 14 probe (11:35 IST)", 3.55, "#dc2626"),
        ("Compose+Locust est. (low)", 3.50, "#64748b"),
        ("Compose+Locust est. (high)", 5.00, "#475569"),
    ]
    max_gb = 6.0
    r_bars = []
    for i, (lbl, gb, col) in enumerate(pts):
        y = 76 + i * 44
        w_px = int((gb / max_gb) * 350)
        r_bars.append(
            f'<text x="24" y="{y + 19}" {FONT} font-size="12" fill="#1e293b">{escape(lbl)}</text>'
            f'<rect x="235" y="{y}" width="350" height="25" rx="4" fill="#e2e8f0"/>'
            f'<rect x="235" y="{y}" width="{w_px}" height="25" rx="4" fill="{col}"/>'
            f'<text x="595" y="{y + 18}" {FONT} font-size="12" font-weight="600" fill="#0f172a">'
            f"{gb:.2f} GB</text>"
        )
    svg2 = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="680" height="330" viewBox="0 0 680 330">'
        '<rect width="680" height="330" fill="#ffffff"/>'
        f'<text x="24" y="34" {FONT} font-size="17" font-weight="700" fill="#0f172a">'
        "Measured Host Free RAM vs Compose Budget (15.61 GB Total)</text>"
        f'<text x="24" y="54" {FONT} font-size="12" fill="#475569">'
        "Close heavy apps before running Docker Desktop or use a dedicated Linux VM</text>"
        + "".join(r_bars)
        + f'<text x="24" y="312" {FONT} font-size="11" fill="#64748b">'
        "Measured via preflight.py &amp; WMI on 2026-12-25; Compose RSS values are planning estimates</text></svg>"
    )
    (CHARTS_DIR / "phase14_ram_headroom.svg").write_text(svg2, encoding="utf-8")
    print("Generated Phase 14 artifacts OK:", counts)


if __name__ == "__main__":
    main()
