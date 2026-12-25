# Capacity & Scalability Report — Stub URL Shortener (`v3.0.0`)

> **Transparency Notice:** Every measurement in this report was executed locally on **isolated `127.0.0.1` servers backed by SQLite 3 (WAL mode) and `REDIS_URL=memory://` in-process emulation** — **NOT** PostgreSQL 16, Redis 7, PgBouncer, Nginx, or a distributed load-generation cluster. No live Render, Neon, Upstash, or Vercel endpoints were tested. All real-infrastructure stages that require absent binaries are explicitly marked `BLOCKED`.

---

## 1. Benchmark Environment & Infrastructure

| Parameter | Measured Value |
|---|---|
| Operating System / Arch | Windows 11 (`10.0.26300-SP0`), `ARM64` |
| CPU Model | `Snapdragon(R) X - X126100 - Qualcomm(R) Oryon(TM) CPU` |
| Physical / Logical Cores | `8` / `8` (max `2,956 MHz`) |
| Total / Free RAM at Start | `15.61 GB` total (`3.31 GB` free during `core`; `3.53 GB` during `profile`; `5.11 GB` during `stability`) |
| Windows Ephemeral TCP Ports | `49152–65535` (`16,384` dynamic ports) |
| Runtime Versions | Python `3.12.10`, FastAPI `0.168.3`, Uvicorn `0.58.0`, SQLAlchemy `2.1.10`, `redis-py 8.2.1`, Locust `2.48.0`, `gevent 26.9.0`, `psutil 7.2.2` |
| Database (Local Suite) | SQLite 3 (WAL mode, `synchronous=NORMAL`, `cache_size=-128000` [128 MB], `mmap_size=268435456` [256 MB], temp disk DB, `20,000` seeded links for `core`/`locust`, `8,000` for `cde`/`mw`/`stability`) |
| Redis (Local Suite) | `memory://` in-process emulation (**NOT** Redis 7) |
| Cache Prewarm Setting | `CACHE_PREWARM_LIMIT=0` (hot keys warmed explicitly and excluded from timed stages; cold keys never prewarmed and never flushed) |
| Load Generator Topology | **Same host** (shared 8-core CPU and RAM between Uvicorn child worker(s) and load generator) |
| Missing Host Binaries | `docker`, `wsl`, `psql`, `postgres`, `redis-server`, `pgbouncer`, `nginx`, `k6` (all absent) |

**How shared-host execution affects validity:**
1. Raw `asyncio` TCP keep-alive tests left the load generator at `45–52%` of 1 core while the single server worker hit `98–113%`, so single-worker raw TCP results are **server-bound**.
2. In the **4-process** scaling run and **all Locust `gevent`/`requests` anonymous runs**, the load generator saturated (`81.6–90.8%` CPU) while servers remained partially idle (`39–42%` in Locust anon), so those numbers are **load-generator-bound**, understating true backend ceiling.
3. No real network RTT (cross-AZ TLS, Neon compute latency, Upstash TLS round-trip) is present on `127.0.0.1`.

### Blocked Real-Infrastructure Stages

| Stage | Status | Exact Blocker |
|---|---|---|
| PostgreSQL 16 (`asyncpg`) capacity & pool contention | `BLOCKED` | No `docker`, `wsl`, `psql`, or `postgres` binary on host |
| Real Redis 7 (cache + AOF Streams + `XAUTOCLAIM`) | `BLOCKED` | No `docker`, `wsl`, or `redis-server` binary on host |
| PgBouncer transaction pooling validation | `BLOCKED` | No `docker`, `wsl`, or `pgbouncer` binary on host |
| Nginx reverse-proxy & multi-replica LB benchmark | `BLOCKED` | No `docker`, `wsl`, or `nginx` binary on host |
| Distributed multi-host Locust workers | `BLOCKED` | Single laptop only; shared CPU/RAM |
| 15-min & 30-min PostgreSQL/Redis soak tests | `BLOCKED` | Requires real PG16 + Redis 7 (free-tier cloud is off-limits) |
| Single-host `c=10,000` hot-cache sweep | `BLOCKED` / stopped | `c=5,000` already hit `1,139/5,000` live sockets and `38.61%` TCP errors |

*(CI integration checks for real `postgres:16-alpine` + dual `redis:7-alpine` exist in `.github/workflows/ci.yml` and `benchmark_reports/postgres_redis/validate_real_infra.py`, separate from this local run.)*

---

## 2. Acceptance Criteria for Sustainable Capacity

Initial engineering targets (not production SLA guarantees):
- Unexpected error rate `< 1.0%` (`0` unexplained HTTP `5xx`)
- Redirect `p95 < 500 ms` and `p99 < 1,000 ms`
- No unbounded queue/memory growth, no connection-pool exhaustion
- Zero lost or duplicated events in analytics reconciliation, zero short-code duplicates, exact atomic rate limits

> **Terminology:** *Virtual users* (Locust) ≠ *concurrent TCP connections* (keep-alive sockets) ≠ *simultaneous in-flight requests* (active server coroutines) ≠ *real human users* (who pause seconds to minutes between clicks).

---

## 3. Capacity Matrix by Workload

### A1. Hot-Cache Redirects — 1 Uvicorn Worker (`asyncio` TCP Keep-Alive, `CACHE_PREWARM_LIMIT=0`, 3 trials × 20K reqs/stage)

| Target Conns | Live Conns | Completed | Median RPS | Min–Max RPS | p50 (ms) | p90 (ms) | p95 (ms) | p99 (ms) | Error % | Server CPU | Server RSS | Gen CPU | Queue After | Sustainable? |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 100 | 100 | 60,000 | **9,467.6** | 9,386–10,121 | 8.51 | 11.20 | **14.24** | 45.80 | 0.00% | 113.1% | 162.6 MB | 51.2% | 23,501 | **YES** |
| 250 | 250 | 60,000 | **6,577.8** | 5,319–10,107 | 38.82 | 51.23 | **57.30** | 132.89 | 0.00% | 100.0% | 195.4 MB | 51.8% | 65,501 | **YES** |
| 500 | 500 | 60,000 | **5,104.6** | 4,804–5,134 | 91.23 | 112.25 | **190.01** | 228.94 | 0.00% | 98.9% | 231.8 MB | 49.6% | 109,501 | **YES** |
| 1,000 | 1,000 | 60,000 | **4,707.8** | 4,459–4,724 | 187.54 | 353.47 | **399.58** | 407.65 | 0.00% | 99.2% | 309.0 MB | 51.5% | 147,501 | **YES** |
| 2,000 | 2,000 | 60,000 | 4,573.3 | 4,215–4,665 | 376.01 | 605.34 | 623.01 | 643.79 | 0.00% | 99.6% | 424.5 MB | 50.0% | 187,501 | **NO** (`p95 > 500 ms`) |
| 5,000 | **1,139** | 10,000 | 4,488.3 | single probe | 218.69 | 423.36 | 428.18 | 435.03 | **38.61%** | 99.3% | 369.2 MB | 49.7% | N/A | **NO** (accept timeout) |

- **0 DB `SELECT`s** across `c=100..2,000` (L1 hit rate ~`100%`; in `c=2,000` trials 2–3, `67` and `933` keys aged past the `60 s` L1 TTL and hit L2 `memory://` with `0` DB `SELECT`s).
- **Important finding:** Under continuous `4.5–10.1K RPS` burst, the `memory` analytics queue grew from `9,501 → 187,501` (`93.8%` of `200,000` max), raising RSS from `139.3 → 438.9 MB` and pulling throughput down from **`10,120.7 RPS` (trial 1, `c=100`) → `4,573.3 RPS` (`c=2,000`)**. `0` events were dropped or rejected.
- **`c=5,000` stop reason:** Server did not crash with a Python traceback (`exit_code: null`); Windows/Uvicorn's 100%-saturated single event loop accepted only `1,139` of `5,000` TCP connections within the `10 s` connect timeout (`3,861` TCP errors = `38.61%`). Testing halted before `c=10,000`.

### A2. Genuine Cold-Cache Distinct Keys (`CACHE_PREWARM_LIMIT=0`, no Redis flush, 500 unique keys/stage)

| Conns | Completed | DB SELECTs | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error % | Server CPU | Sustainable? |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 100 | 500 | 104* | **1,676.8** | 3.45 | 201.33 | 242.86 | 0.00% | 100.0% | **YES** |
| 250 | 500 | 251* | 1,023.9 | 135.71 | 397.39 | 432.96 | 0.00% | 90.2% | **YES** |
| 500 | 500 | 500 | 849.2 | 325.28 | 513.09 | 557.74 | 0.00% | 97.3% | **NO** (`p95 > 500 ms`) |

*(\*In `c=100` and `c=250`, the `500` requests cycled across `500` keys with `l1_misses_delta` of `171`/`337` because some worker sockets reused keys across batches before reading distinct offsets; `c=500` produced an exact 1:1 `500` misses and `500` DB `SELECT`s.)*

### B. Singleflight & Cold-Cache Stampede (`1` brand-new cold key per stage, TCP barrier)

| Synchronized Clients | DB `SELECT`s | Coalesced Waiters | L1 Misses | HTTP `307` | Bad Locations | Error % | RPS | p50 (ms) | p95 (ms) | p99 (ms) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | **1** | 99 | 100 | 100/100 | 0 | 0.00% | 2,982.6 | 25.04 | 26.16 | 26.23 |
| 250 | **1** | 249 | 250 | 250/250 | 0 | 0.00% | 5,047.3 | 28.21 | 31.74 | 32.54 |
| 500 | **1** | 499 | 500 | 500/500 | 0 | 0.00% | 6,504.4 | 42.88 | 54.90 | 55.34 |
| 1,000 | **1** | 719 | 720 | 1,000/1,000 | 0 | 0.00% | 5,929.5 | 81.28 | 91.76 | 116.44 |

At `c=1,000`, `720` requests entered singleflight before the leader populated L1 (`1` leader + `719` coalesced waiters), and the remaining `280` requests arrived across the next event-loop tick and hit the freshly warmed L1 cache directly — **still exactly `1` DB `SELECT`**.

### C. Link Creation Capacity (JWT Bearer, uniqueness verified, test-owned bulk cleanup `100%`)

| Mode | Conns | Created | Duplicates | Links/sec | DB Queries/Link | p50 (ms) | p95 (ms) | p99 (ms) | Errors | Sustainable? |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Single `POST /api/links` | 10 | 200 | **0** | **162.9** | 3.00 | 14.07 | 152.69 | 773.25 | 0 | **YES** |
| Single `POST /api/links` | 50 | 200 | **0** | 124.3 | 3.00 | 218.38 | 729.75 | 1,230.47 | 0 | NO (`p95 > 500 ms`) |
| Single `POST /api/links` | 100 | 200 | **0** | 134.7 | 3.00 | 420.04 | 1,105.70 | 1,282.17 | 0 | NO (`p95 > 500 ms`) |
| Bulk-100 `POST /api/links/bulk` | 1 | 500 | **0** | **3,474.2** | **0.03** | 28.52 | 30.11 | 30.11 | 0 | **YES** |
| Bulk-100 `POST /api/links/bulk` | 5 | 500 | **0** | 3,089.5 | 0.03 | 134.41 | 160.17 | 160.17 | 0 | **YES** |
| Bulk-100 `POST /api/links/bulk` | 10 | 1,000 | **0** | 2,166.8 | 0.03 | 294.31 | 453.84 | 453.84 | 0 | **YES** |

### D. Analytics Pipeline Capacity & Reconciliation (`delivery_policy="durable"`)

| Backend | Run | Conns | Accepted | Flushed | DB Clicks Δ | Raw Events Δ | Pending Outbox | Dropped | Accept RPS | Process RPS | p95 (ms) | p99 (ms) | RSS Δ (MB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `memory` | Baseline | 200 | 10,000 | 9,929* | 9,929 | 9,929 | 0 | 0 | **10,549.1** | **6,131.1** | 31.02 | 55.01 | -6.8 (peak q 6,844) |
| `outbox` | Baseline (ORM) | 50 | 1,500 | 1,489 | 1,500 | 1,500 | 0 | 0 | 262.8 | 260.7 | 239.92 | 1,519.73 | +5.0 |
| `outbox` | Baseline (ORM) | 100 | 1,500 | 1,500 | 1,500 | 1,500 | 0 | 0 | 203.4 | 203.3 | 510.63 | 2,200.91 | +9.7 |
| `outbox` | Baseline (ORM) | 250 | 1,500 | 1,500 | 1,500 | 1,500 | 0 | 0 | 197.7 | 197.6 | 1,133.85 | 2,556.01 | +18.3 |
| `outbox` | **Exp 1 (Core INSERT)** | 50 | 1,500 | 1,500 | 1,500 | 1,500 | 0 | 0 | 256.7 | 255.6 | 229.52 | 1,065.78 | -7.7 |
| `outbox` | **Exp 1 (Core INSERT)** | 100 | 1,500 | 1,499† | 1,500 | 1,500 | 0 | 0 | 239.1 | 238.3 | 515.05 | 1,587.73 | -8.8 |
| `outbox` | **Exp 1 (Core INSERT)** | 250 | 1,500 | 1,501† | 1,501 | 1,501 | 0 | 0 | 430.8 | 430.6 | 678.59 | 811.41 | +14.3 |
| `outbox` | **Exp 4 (Precompiled)** | 50 / 100 / 250 | 1,500 ea | — | — | — | 0 | 0 | 256.1 / **471.0** / **575.7** | — | 231.9 / **125.3** / **363.4** | 1,639 / **294.8** / **656.8** | — |
| `streams` | Real Redis 7 | — | — | — | — | — | — | — | `BLOCKED` | `BLOCKED` | — | — | — |

- *(\*71 events were popped from `asyncio.Queue` and still committing inside `_persist_memory_batch()` when the benchmark poll loop exited on `queue_depth == 0`. `0` dropped.)*
- *(†1 warm-boundary event rolled from `c=100` into `c=250`; total across `c=50/100/250` is exact **`4,500 / 4,500` clicks and raw events** with `0` pending and `0` duplicates.)*

### E. API-Key Authentication & Atomic Rate-Limit Capacity (`RATE_LIMIT_ENABLED=true`, `memory://`)

- **Redirect rate-limit overhead** (`c=500`, `10,000` hot reqs, `limit=100,000/min`): **`5,536.7 RPS`**, `p50=86.61 ms`, `p95=127.19 ms`, `p99=159.81 ms`, `0.00%` error, `97.4%` CPU — negligible overhead on `memory://`. *(Real Redis 7 Lua RTT adds ~0.5–2 ms LAN or ~20 ms cross-region TLS.)*
- **Atomic per-key limit (`limit=200`, `400` concurrent):** exact **`{"200": 200, "429": 200}`** (`atomic_limit_exact: true`).
- **Per-key isolation (`read` key right after `limited` key hit `429`):** exact **`{"200": 50}`**.
- **`401` invalid key / `403` missing scope (`links:read` calling `POST /api/links`):** exact **`{"401": 50}`** and **`{"403": 20}`**.
- **`GET /api/links?limit=10&include_total=false` via `X-API-Key`:** Baseline (ORM): `c=50` → `142.9 RPS` (`p95=523.14 ms`) · `c=100` → `94.9 RPS` (`p95=2,813.19 ms`). Exp 3 (Core JOIN, 3 trials): `c=50` → med `121.5 RPS` (`102.2–174.3`, bimodal) · `c=100` → med **`111.8 RPS`** (`106.2–217.3`, `p95=2,509.29 ms`). *(Intentional uncached lookup for instant revocation; bimodal spread stems from two `aiosqlite` `NullPool` checkouts/req.)*

### F. Real Locust Headless Runs (`loadtest/locust/locustfile.py`, HTML Reports Saved)

| Run | Users | Verdict | Reqs | Fail % | RPS | Overall p95 / p99 (ms) | Redirect p95 / p99 (ms) | Server CPU | Gen CPU | Notes |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| `anon_c100` (baseline) | 100 | `PASS` | 43,261 | 0.0% | 1,788.53 | 49 / 100 | 49 / 100 | 41.5% | **85.0%** | Load-gen-bound |
| `anon_c250` (baseline) | 250 | `PASS` | 37,510 | 0.0% | 1,503.23 | 220 / 350 | 220 / 350 | 41.5% | **90.8%** | Load-gen-bound |
| `anon_c500` (baseline) | 500 | `WARNING` | 25,691 | 0.0% | 1,059.42 | 560 / 2,600 | 560 / 2,600 | 39.2% | **86.2%** | Load-gen-bound |
| `apikey_c50` (baseline, `RL=off`) | 50 | `PASS` | 1,749 | 0.0% | 86.43 | 1,800 / 2,500 | N/A | 45.5% | 24.9% | `200:925, 201:300, 401:194, 403:330`; 300/300 cleaned |
| `mixed_c100` (baseline, 106K events) | 100 | `WARNING` | 4,651 | 0.0% | 176.86 | 7,600 / 7,890 | 220 / 290 | **285.5%** | 31.8% | `breakdown` p95 = **7,600 ms**; 515/515 cleaned |
| `mixed_c250` (baseline, 106K events) | 250 | `FAIL` | 4,074 | 0.0% | 183.49 | 9,600 / 9,756 | 900 / 2,800 | **260.4%** | 34.4% | **Auto-stopped** (`p95 > 2,500 ms`); 450/450 cleaned |
| **`mixed_c100` (Exp 2, 106K events)** | 100 | **`PASS`** | 12,076 | 0.0% | **479.43** | 1,200 / 2,900 | **73 / 150** | **115.0%** | 69.6% | `breakdown` p50 **18 ms** (`+171.1%` RPS); 1,410/1,410 cleaned |
| **`mixed_c250` (Exp 2, 106K events)** | 250 | **`PASS`** | 14,432 | 0.0% | **569.80** | 2,100 / 3,200 | **110 / 940** | **126.9%** | 78.6% | `breakdown` p50 **27 ms** (`+210.5%` RPS), no auto-stop; 1,500/1,500 cleaned |
| **`edge_cases_c50` (`404`/`410`/`307`)** | 50 | **`PASS`** | 5,487 | 0.0% | **383.36** | 41 / — | — | — | — | `307:1657, 404:2183, 410:1647` |

**Locust Interactive HTML Reports (9 total, each ~955 KB):**
- Baseline: [anon_c100](loadtest/locust/reports/capacity/anon_c100/2026-12-25_034813_local_custom/report.html) · [anon_c250](loadtest/locust/reports/capacity/anon_c250/2026-12-25_034839_local_custom/report.html) · [anon_c500](loadtest/locust/reports/capacity/anon_c500/2026-12-25_034905_local_custom/report.html) · [apikey_c50](loadtest/locust/reports/capacity/apikey_c50/2026-12-25_035024_local_custom/report.html) · [mixed_c100](loadtest/locust/reports/capacity/mixed_c100/2026-12-25_034931_local_custom/report.html) · [mixed_c250](loadtest/locust/reports/capacity/mixed_c250/2026-12-25_034959_local_custom/report.html)
- After Exp 2 & Edge Cases: [mixed_c100](loadtest/locust/reports/capacity/exp2_after/mixed_c100/2026-12-25_035628_local_custom/report.html) · [mixed_c250](loadtest/locust/reports/capacity/exp2_after/mixed_c250/2026-12-25_035655_local_custom/report.html) · [edge_cases_c50](loadtest/locust/reports/capacity/edge_cases_c50/2026-12-25_043431_local_custom/report.html)

---

## 4. Multi-Worker Scaling (`1`, `2`, `4` Processes)

> **Caveat:** With `REDIS_URL=memory://`, L1 cache, L2 cache, and rate-limit counters are **per-process (not shared)**. This measures HTTP CPU scaling only — **NOT** cross-worker Redis invalidation, fencing, or rate-limit consistency (which are `BLOCKED` locally without Redis 7 / PG16).

| Processes | Mode | Conns | Median RPS | p95 (ms) | p99 (ms) | Total Server CPU | Total Server RSS | Gen CPU | Error % |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | `uvicorn_workers` | 500 | 5,828.0 | 138.16 | 148.50 | 98.8% | 158.2 MB | 55.6% | 0.00% |
| 1 | `uvicorn_workers` | 1,000 | 5,492.0 | 264.19 | 295.59 | 95.2% | 222.5 MB | 49.0% | 0.00% |
| 2 | `independent_processes_round_robin` | 500 | 8,014.0 | 120.47 | 200.42 | 175.6% | 343.1 MB | 77.8% | 0.00% |
| 2 | `independent_processes_round_robin` | 1,000 | **8,707.3** | 173.50 | 217.60 | 202.1% | 407.4 MB | **87.5%** | 0.00% |
| 4 | `independent_processes_round_robin` | 500 | 8,271.4 | **87.96** | **126.38** | 224.7% | 684.8 MB | **85.0%** | 0.00% |
| 4 | `independent_processes_round_robin` | 1,000 | 7,720.0 | 182.74 | 236.89 | 233.1% | 807.9 MB | **81.6%** | 0.00% |

At `4` processes, the shared-host load generator reached `81.6–85.0%` CPU while 4 processes used only `2.25–2.33` cores combined, and RSS scaled linearly (`~171–202 MB/proc`).

---

## 5. 5-Minute Sustained Stability Run (`300 s`, `c=50`, `ANALYTICS_BACKEND=memory`, `20 ms` pacing)

| Metric | Value |
|---|---|
| Total Redirects (`HTTP 307`) | **`446,061`** |
| TCP Errors / HTTP `5xx` | **`0` / `0`** |
| Per-Window RPS (20 × 15s windows) | `1,454.1 – 1,529.1 RPS` (rock-steady) |
| Per-Window `p50` / `p95` / `p99` | `3.69–6.09 ms` / `28.26–35.85 ms` / `40.70–49.49 ms` |
| Queue Depth (throughout run) | `0 – 407` (bounded, no buildup) |
| Server CPU Trend | `60.6%` (`w=1`) → `82.9%` (`w=20`) (SQLite B-tree/index growth) |
| Server RSS Trend | `160.4 MB` (`w=1`) → `255.1 MB` (`w=6`) → `318.1 MB` (`w=20`) *(decelerating; consistent with `PRAGMA mmap_size=256 MB` + `cache_size=128 MB` mapping the growing `446K`-row SQLite DB)* |
| Reconciliation at `0.27 s` Drain | Accepted `446,061`, flushed/DB clicks/raw events **`446,048`**, `dropped=0`, `pending_outbox=0` *(13 events were popped from the queue and in-flight during the drain poll; raw JSON records `zero_loss_verified: false`)* |

*(15-minute and 30-minute sustained PostgreSQL/Redis soak tests are `BLOCKED` locally.)*

---

## 6. Charts & Data Artifacts

- Machine-readable files: [capacity_summary.json](benchmark_reports/capacity/capacity_summary.json) · [capacity_matrix.csv](benchmark_reports/capacity/capacity_matrix.csv) · [latency_percentiles.csv](benchmark_reports/capacity/latency_percentiles.csv) · [resource_utilization.csv](benchmark_reports/capacity/resource_utilization.csv)
- Companion reports: [PRODUCTION_READINESS_REPORT.md](PRODUCTION_READINESS_REPORT.md) · [DATABASE_PERFORMANCE_REPORT.md](DATABASE_PERFORMANCE_REPORT.md) · [REDIS_PERFORMANCE_REPORT.md](REDIS_PERFORMANCE_REPORT.md) · [RELIABILITY_AND_FAILURE_TEST_REPORT.md](RELIABILITY_AND_FAILURE_TEST_REPORT.md) · [STABILITY_TEST_REPORT.md](STABILITY_TEST_REPORT.md) · [SECURITY_AUDIT_REPORT.md](SECURITY_AUDIT_REPORT.md) · [bottleneck_analysis.md](bottleneck_analysis.md) · [before_after_comparison.md](before_after_comparison.md) · [RESUME_PERFORMANCE_ACHIEVEMENTS.md](RESUME_PERFORMANCE_ACHIEVEMENTS.md) · [INTERVIEW_PREP_GUIDE.md](INTERVIEW_PREP_GUIDE.md)

![Concurrent Users vs RPS](benchmark_reports/capacity/charts/01_users_vs_rps.svg)
![Concurrent Users vs p95 Latency](benchmark_reports/capacity/charts/02_users_vs_p95_latency.svg)
![Concurrent Users vs p99 Latency](benchmark_reports/capacity/charts/03_users_vs_p99_latency.svg)
![CPU Utilization vs Concurrency](benchmark_reports/capacity/charts/04_cpu_vs_concurrency.svg)
![Memory vs Test Duration](benchmark_reports/capacity/charts/05_memory_vs_duration.svg)
![Error Rate vs Concurrency](benchmark_reports/capacity/charts/06_error_rate_vs_concurrency.svg)
![Sustainable Capacity by Workload](benchmark_reports/capacity/charts/07_sustainable_capacity_by_workload.svg)

---

## 7. Direct Answers to All 10 Capacity Questions

1. **How many concurrent users did the backend handle successfully?**
   Up to **`1,000` concurrent active keep-alive connections** on 1 worker within the `p95 < 500 ms` target (`0.00%` errors, `4,707.8 RPS`, `p95 = 399.58 ms`), and `2,000` connections with `0.00%` errors at `p95 = 623.01 ms`. `5,000` hit `1,139/5,000` live sockets (`38.61%` TCP errors). With Locust virtual users (`0.05–0.2 s` wait) on the mixed `75/10/8/4/3%` workload after Exp 2, **`250` virtual users** passed (`PASS`, `0.0%` errors, redirect `p95 = 110 ms`). *Do not conflate these with simultaneous real-world human users.*
2. **What was the maximum sustainable RPS?**
   **`9,467.6` median RPS** (`c=100`, `p95=14.24 ms`) for hot L1 redirects on 1 worker (`memory` analytics); **`4,707.8` RPS** sustained at `c=1,000` (`p95=399.58 ms`); **`8,707.3` RPS** across 2 independent `memory://` processes (`c=1,000`, HTTP CPU scaling only); and **`569.80` RPS** on Locust `mixed_c250` after Exp 2.
3. **How many redirects per second?**
   Hot L1: **`4,707.8–9,467.6 RPS`** (`1` worker, TCP keep-alive); Cold distinct DB reads: **`1,676.8 RPS`** (`c=100`, `p95=201.33 ms`) down to **`849.2 RPS`** (`c=500`, `p95=513.09 ms`); Singleflight 1-key stampede (`c=500`): **`6,504.4 RPS`** with `1` DB `SELECT`.
4. **How many link creations per second?**
   Single `POST /api/links`: **`162.9 links/s`** (`c=10`, `p95=152.69 ms`, `3.0` queries/link, `0` duplicates). Bulk-100 `POST /api/links/bulk`: **`3,474.2 links/s`** (`c=1`, `p95=30.11 ms`, `0.03` queries/link, `0` duplicates).
5. **How many analytics events per second?**
   `memory` (`durable`): **`10,549.1` accept/s** and **`6,131.1` process/s** (`c=200`, `p95=31.02 ms`). Durable `outbox` (SQLite disk `COMMIT` per click): **`262.8` accept/s** baseline (`c=50`) → **`430.8` accept/s** after Exp 1 (`c=250`, `+117.9%` vs `197.7` baseline). `streams` on real Redis 7 is `BLOCKED`.
6. **What was p95 and p99 latency?**
   Hot L1 (`1w`): `c=100` **`14.24 / 45.80 ms`**, `c=500` **`190.01 / 228.94 ms`**, `c=1,000` **`399.58 / 407.65 ms`**, `c=2,000` `623.01 / 643.79 ms`. Mixed Locust `c=250` after Exp 2: redirect **`110 / 940 ms`**, overall `2,100 / 3,200 ms` (down from `900 / 2,800 ms` redirect and `9,600 / 9,756 ms` overall).
7. **What was the first bottleneck?**
   - **Mixed traffic:** `GET /api/analytics/breakdown` firing 6 full-table `JOIN` + `GROUP BY` scans per request over `106K` rows (`p50=3.9–6.4 s`, `p95=7.6–9.6 s`, `285.5%` CPU) — resolved by Exp 2.
   - **Durable outbox:** SQLAlchemy ORM `Session` overhead (`73%` of CPU in `state_changes._go` / `greenlet_spawn`) plus SQLite's single-writer commit lock — ORM overhead cut `40.2%` by Exp 1.
   - **Hot redirects:** Single-core Python event loop saturation (`~100%` CPU) and `memory` analytics queue buildup (`187.5K` queued events adding ~`300 MB` RSS).
   - **Locust anon / 4-proc scaling:** Single-host load-generator CPU saturation (`81.6–90.8%`).
8. **What hardware and infrastructure produced these results?**
   Windows 11 ARM64 laptop, Snapdragon X X126100 (8 cores), `15.61 GB` RAM, Python `3.12.10`, SQLite WAL + `REDIS_URL=memory://`, single shared host (`127.0.0.1`). Real PostgreSQL 16 and Redis 7 were **not** available on this host.
9. **What optimizations improved capacity?**
   - **Exp 1 (`_write_outbox()` Core `INSERT`):** `-40.2%` CPU (`903.15 → 540.21 ms` / 300 events), `+117.9%` `outbox` `c=250` throughput (`197.7 → 430.8 accept/s`), `p99 -68.3%`.
   - **Exp 2 (`AnalyticsService.get_breakdown()` LRU+TTL singleflight cache):** `mixed_c100` RPS **`+171.1%`** (`176.86 → 479.43`), `mixed_c250` RPS **`+210.5%`** (`183.49 → 569.80`, stopped triggering auto-stop), `breakdown` p50 **`-99.5%`** (`3,900 → 18 ms`).
10. **What is the next capacity limit to address?**
    Run the full suite on **real Linux PostgreSQL 16 + dual Redis 7 (cache + AOF Streams) + PgBouncer + Nginx** with distributed Locust workers; evaluate Redis-backed shared breakdown caching / pre-aggregated dimension rollups for multi-replica dashboards; and optionally unify `X-API-Key` auth into the route session (eliminating the second session checkout without caching away instant revocation).
