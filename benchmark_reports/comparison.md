# Before vs. After Benchmark Comparison (`Suite A`)

**Environment:** Windows 11 ARM64 (`Snapdragon X Oryon`, 8 cores, `15.61 GB` RAM), Python `3.12.10`, **SQLite WAL + `InMemoryRedis` (`memory://`)**, 100,000 seeded URL rows, `Location`-validated `ok_rps`.
**Suite B (Real PostgreSQL 16 + Redis 7 + Docker):** **BLOCKED / NOT EXECUTED** — see [BLOCKED_STATUS.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/postgres_redis/BLOCKED_STATUS.md).

> **Important Confounder Disclosure (Laptop Clock/Power State):** During the optimized run, single-worker `hot_zipf c=200` on the **exact same binary** scored **`3,008.4` mean `ok_rps`** in Phase 1 (same low-clock state as baseline `3,059.2`), then **`9,753.0` mean `ok_rps`** in the 180s soak and **`9,155.9` mean `ok_rps`** in the Phase 4 rerun (high-clock window — `opt_4p c=1,000` also jumped to `30,071.9 ok_rps`). Therefore, we report **both** windows honestly and **never** attribute laptop clock-state jumps purely to code changes.

## Comparable Table (All Numbers Measured on This Host)

| Metric | Original Baseline (`benchmark_audit/`) | Optimized (`benchmark_reports/`) | Delta / Note |
|---|---:|---:|---|
| Hot top-1K, `c=200` (`L1=10K`, 3×) | `3,059.2` RPS (`p95 88.3 ms`) | `3,008.4` RPS (Phase 1 low-clock) / `9,155.9` RPS (rerun high-clock, `p95 31.6 ms`) | **-1.7%** in same low-clock window (no false claim of 3×!) |
| Hot top-1K, `c=500` (`L1=10K`, 3×) | `2,726.1` RPS (`p95 225.7 ms`) | `2,448.2` RPS (Phase 1 low-clock, `p95 298.1 ms`) | **-10.2%** (durability/event_id/rollup overhead in same window) |
| Cold Zipf 10K (`c=200`, `prewarm=0`) | `882.7` RPS (`p95 1,107.8 ms`) | **`1,212.9` RPS (`p95 980.9 ms`)** | **`+37.4%` RPS**, **`-11.5%` p95** (same low-clock window) |
| Zipf ALL 100K (`c=200`, `prewarm=0`) | `1,108.6` RPS (`p95 961.1 ms`) | `1,091.4` RPS (`p95 948.4 ms`) | `-1.6%` RPS, `-1.3%` p95 (parity) |
| Uniform Random 100K (`L1=10K`, `c=200`) | `294.1` RPS (`p95 1,579.7 ms`) | **`379.5` RPS (`p95 1,307.0 ms`)** | **`+29.0%` RPS**, **`-17.3%` p95** (same low-clock window) |
| Uniform Random 100K (`L1=120K`, sweep) | N/A | **`489.0` RPS (`p95 1,013.2 ms`)** | Separate capacity run (only 3,912 draws in 8s -> `2.86%` hit) |
| Single `POST /api/links` (`c=25`, RL ON) | `50.2` RPS (`p95 962.2 ms`) | **`166.1` RPS (`p95 324.7 ms`)** | **`+230.9%` (`3.3×`)*** *(partly high-clock + `INSERT ... RETURNING`)* |
| Bulk-100 `POST /api/links/bulk` (`c=10`) | `9.2` req/s (`917` links/s) | **`9.7` req/s (`970` links/s)** | **`+5.4%`*** (`max_links=200K` rerun) |
| Mixed + RL ON (`c=200`) | `334.2` RPS (`p95 2,510.4 ms`) | **`1,154.2` RPS (`p95 682.5 ms`)** | **`+245.4%` (`3.45×`)*** *(partly high-clock + `click_rollups`)* |
| `4p` `c=1,000` (3×) | `5,675.6` RPS (`p95 198.1 ms`) | **`30,071.9` RPS (`p95 46.0 ms`)** | High-clock window (`sysCPU 82.2%`, `0.00%` errs)* |
| `4p` `c=2,000` (3×) | `5,491.2` RPS (`p95 502.6 ms`) | **`28,192.7` RPS (`p95 154.2 ms`)** | High-clock window (`sysCPU 77.3%`, `0.00%` errs)* |
| `4p` `c=3,000` | `6,021.4` RPS (`112 initErr` t3) | **`26,983.0` RPS (`p95 218.8 ms`, `0 initErr`)** | 1 trial, high-clock window (`sysCPU 72.3%`)* |
| Cache hit (Hot / Zipf-100K / Random-100K) | `100.0%` / `72.8%` / `1.84%` | `100.0%` / `74.7%` / `2.42%` | Slightly higher steady hits |
| Cold-stampede (`c=200` barrier) | `2` DB `SELECT`s, `199` coalesced | `2` DB `SELECT`s, `199` coalesced | `200/200` valid `307`, `0` loc mismatches |
| Analytics drain rate (live 180s soak) | `~1,720` events/s | **`~4,334` events/s** (`910,164 / ~210s`) | **`+152%` (`2.5×`)** live drain |
| Analytics **silent drops** (180s soak) | **`29,464` dropped** (`5.4%`) | **`0` dropped** (`815,055` explicitly rejected) | **100% eliminated silent drops** |
| Analytics 100K reconciliation (`streams` / `outbox`) | N/A | **`15,836/s` / `12,825/s` drain**, **`0` loss**, `balanced=True` | `100,000 == 100,000 == 100,000` |
| Single-worker peak RSS (180s soak) | `128.7 → 178.9 MB` (climbing) | `179.8 → 274.2 MB` (flat `~270–284 MB` slices 5–12) | Higher plateau due to `2,000` adaptive batch + `3.2×` soak RPS |

*\*Asterisked runs executed during a higher CPU-clock window (`sysCPU` / `srvCPU` confirmed higher throughput even on unmodified hot path); do not treat those deltas solely as software speedup without re-running baseline & optimized back-to-back on a pinned Linux host.*

## Charts

- [before_after_rps.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/charts/before_after_rps.svg)
- [cache_capacity_sweep.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/charts/cache_capacity_sweep.svg)

## Note on Initial Phase 4 Quota Behavior

In `optimized_results.json`, the first Phase 4 pass returned `100%` HTTP `429` on `create_single`/`create_bulk` and `5.26%` `429` on `mixed` because the new per-user `max_links=10,000` quota correctly rejected writes from the 5 seeded users (each already owned `20,000` links). [rerun_phase4_results.json](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/optimized/rerun_phase4_results.json) sets `max_links=200,000` on those seeded accounts so valid write throughput is measured cleanly (`0.00%` errors).
