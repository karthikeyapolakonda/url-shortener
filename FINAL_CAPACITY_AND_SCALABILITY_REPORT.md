# Final Capacity and Scalability Report — Stub URL Shortener (`v3.0.0`)

**Date:** `2026-12-25` | **Base Commit:** `ccd3260` (+ uncommitted Phase 11–12 fixes)  
**Verified Platform:** Windows 11 Home `ARM64` (`Snapdragon X X126100`, `8` cores, `15.61 GB` RAM / `4.12 GB` free at Phase 12 probe), Python `3.12.10`.

---

## 1. Honest Executive Summary

- **What IS independently verified (local SQLite WAL + `memory://`, single host):**
  - Hot L1 redirect (`1w`, 3 trials × 20K reqs): **`9,467.6 RPS`** (`c=100`, `p95=14.24 ms`), **`4,707.8 RPS`** (`c=1,000`, `p95=399.58 ms`, `0%` err). Saturation above `c=2,000` (`c=5,000`: `1,139/5,000` live sockets, `38.61%` TCP err).
  - Multi-process (`memory://` per-process caveat): `2p c=1,000` = **`8,707.3 RPS`** (`gen_cpu=87.5%`).
  - Cold distinct redirects (`1w`): `1,676.8 / 1,023.9 / 849.2 RPS` (`c=100 / 250 / 500`).
  - Singleflight 1-key cold stampede (`100/250/500/1000`): **`1` DB `SELECT`** at every tier (`0%` err).
  - Writes: single `162.9 links/s` (`c=10`, `0` dupes); bulk-100 **`3,474.2 links/s`** (`c=1`, `0.03` q/link).
  - Durable outbox (`Exp 4` pre-compiled Core `INSERT`): `256.1 / 471.0 / 575.7 accept/s` (`c=50/100/250`; `2.91×` baseline at `c=250`).
  - Mixed Locust (`106K` `click_events`): `c=100` `176.86 → 479.43 RPS (+171.1%)`; `c=250` `FAIL 183.49 → PASS 569.80 RPS (+210.5%)`.
  - Stability (`5m`, `c=50`, `memory`): `446,061` redirects, `0` errors (`WARNING` on RSS `160→318 MB` due to SQLite `mmap_size=256 MB`).
- **What is NOT verified yet (`BLOCKED` / `NOT RUN`):**
  - Real PostgreSQL 16 (`asyncpg`) TPS & `EXPLAIN (ANALYZE, BUFFERS)`
  - Real dual Redis 7 (`cache` vs AOF `streams`) latency & hit ratios
  - PgBouncer `1.22.1-p0` transaction pooling under concurrent load
  - Nginx `1.27-alpine` proxying & live multi-container fault injection
  - Distributed Locust `100 → 10,000` VUs and `5m`/`15m`/`30m`/`60m` real-infra soaks

> **Do NOT extrapolate** single-host SQLite WAL numbers to claim "10,000 concurrent users on PostgreSQL/Redis" or "production-ready". Run [run_real_infra_validation.sh](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/run_real_infra_validation.sh) on a WSL2/Docker or Linux VM first.

---

## 2. Phase 12 Visual Artifacts (Actual Measured Data Only)

- [01_phase12_status_breakdown.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/phase12_execution/charts/01_phase12_status_breakdown.svg)
- [02_host_ram_budget.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/phase12_execution/charts/02_host_ram_budget.svg)
- [03_sqlite_verified_hot_vs_locust.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/phase12_execution/charts/03_sqlite_verified_hot_vs_locust.svg)
- [04_outbox_exp_progression.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/phase12_execution/charts/04_outbox_exp_progression.svg)
- Data tables: [phase12_verified_metrics.csv](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/phase12_execution/phase12_verified_metrics.csv), [phase12_status_matrix.csv](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/phase12_execution/phase12_status_matrix.csv).

---

## 3. Known Remaining Bottlenecks & Next Optimizations (Post-PG16 Measurement Only)

1. Move `AnalyticsService.get_breakdown()` bounded TTL cache (`10 s`) to Redis L2 for cross-replica consistency (currently per-process).
2. Share the request `AsyncSession` in `X-API-Key` auth to avoid the second DB checkout per authenticated API call (`94.9–142.9 RPS` locally) while keeping instant revocation.
3. Run distributed Locust from a **separate VM** when measuring `2,500–10,000` VUs so gevent CPU never caps server RPS.
