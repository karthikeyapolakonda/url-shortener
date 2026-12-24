# Audit Methodology & Measurement Definitions

## 1. Purpose

This audit independently tests and critiques every previously reported performance claim for the **Stub URL Shortener** (`backend/`). Rather than optimizing for peak numbers, it attempts to **falsify** weak measurements, expose hidden errors or synthetic workloads, and separate verified **SQLite WAL + in-memory cache** behavior from unverified **PostgreSQL + Redis + Docker** claims.

## 2. Precise Concurrency Terminology (Do Not Conflate)

| Term | Exact Definition | What It Means in This Audit |
|---|---|---|
| **Virtual User (VU)** | A coroutine/greenlet task inside the load generator executing a loop (`send -> wait response -> repeat`). | Configured target concurrency (`50` to `3,000`). **Zero think time** (`0.0s`) between requests. |
| **Concurrent TCP Connections** | Open persistent HTTP/1.1 keep-alive sockets established with the server (`actually_connected_vus`). | Equals `target_vus - init_conn_errors`. In `opt_cluster4_v3_report.json` at `c=4,000`, `1,373` sockets failed to connect (`InitOSError`), so only `~2,627` TCP sockets were actually open. |
| **Active In-Flight HTTP Requests** | Requests sent by connected VUs for which the server has not yet returned the full response. | Roughly equals `actually_connected_vus` under zero think time (each VU sends 1 request at a time, no pipelining). |
| **Concurrent HTTP RPS** | Completed valid HTTP responses divided by actual elapsed wall-clock measurement duration (`ok_requests / actual_elapsed_s`). | Excludes failed TCP connects (`Init*`), HTTP errors, timeouts, and I/O errors. |
| **Simultaneous Real Human Users** | Real people browsing with realistic think time (seconds to minutes between clicks), DNS/TLS/WAN RTT, and bursty arrival patterns. | **NOT directly measured** by zero-think-time localhost load tests. Converting RPS into guaranteed "50,000–80,000 concurrent real users" is speculative and depends on unproven traffic-model assumptions. |

## 3. Defects Identified in Historical Benchmarking Code & Reports

Auditing [load_test.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/loadtest/load_test.py) and historical JSON reports revealed seven material measurement flaws:

1. **Failed TCP connect attempts inflated RPS (`load_test.py` line 422):**
   - `total = ok + errors`, where `errors` included `InitConnectionRefusedError` and `InitOSError` raised during the connection phase.
   - `rps = total / max(0.001, duration_s)`.
   - Example (`opt_cluster4_v3_report.json`, `c=4000`): `total=83,218`, `ok=81,845`, `InitOSError=1,373`. Reported `16,643.6 RPS` vs actual `ok_rps = 81,845 / 5.0 = 16,369.0 RPS` (`274.6` failed connects/sec counted as throughput).
2. **Nominal duration instead of actual elapsed window (`load_test.py` line 422):**
   - Divided by configured `duration_s` (`5.0s`) rather than `(last_response_ts - first_measure_send_ts)`.
3. **No redirect `Location` header validation (`load_test.py` lines 98–114):**
   - Only checked HTTP status code `307`, never verifying that `Location` matched the expected destination URL for that `short_code`.
4. **Synthetic `100.00%` cache hit ratio (`benchmark_v3_fast_redirect.json`):**
   - Prewarm loaded the top `1,000` links ordered by `clicks DESC`; the seed script assigned `TOTAL_URLS - i` clicks and the hot-cache test sampled exclusively from `codes[:1000]`. Consequently, `l1.misses = 0`, `l2.hits = 0`, and `singleflight_coalesced = 0`.
5. **Cross-run DB SELECT reduction comparison (`README.md` lines 286–289):**
   - Claimed `97.1%` (`3,102 -> 90`) and `98.7%` (`3,314 -> 42`) reductions compared `db_only` from `benchmark_100k_keepalive.json` (`2,443`/`2,478` reqs in 5s) against `cached` from a separate later run `benchmark_100k_execmany.json` (`16,033`/`9,748` reqs in 5s). Raw window totals omit both the throughput difference (per-req reduction was actually larger) and the 1s warmup included in `ops/stats` deltas.
6. **Unflushed analytics events at snapshot time:**
   - `benchmark_v3_fast_redirect.json` (`single_fast_raw1`): `enqueued=279,613`, `flushed=274,903`, `queue_depth=4,210` (500 in-flight), no post-shutdown DB `SUM(clicks)` check.
   - `opt_cluster4_v3_report.json` (port `8011`): `enqueued=157,776`, `flushed=86,000`, `queue_depth=71,276` (**45.2% unflushed**).
   - `opt_single_v2_report.json`: `dropped_total=18,173` (and `1` HTTP `503`).
7. **Single-run 5-second bursts & venv stub telemetry:**
   - Single 5s runs on a shared 8-core Windows laptop showed **2.1x variance** (`single_fast_raw1` `c=500`: `10,431.6 RPS` vs `single_fast_agg` `c=500`: `4,957.4 RPS`).
   - `benchmark_100k_report.json` (Locust) measured the `.venv` launcher stub PID (`avg_cpu_pct=0.0, peak_rss_mb=6.3`).

## 4. Independent Audit Harness (`audit_runner.py`)

To eliminate those defects without modifying application code (`backend/app/`), [audit_runner.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/audit_runner.py) enforces:

- **Exact validation:** checks both HTTP status code AND exact `Location` header on every `307` redirect.
- **Honest error accounting:** separates `init_conn_errors`, `http_errors`, `location_mismatches`, `timeouts`, and `io_errors`; reports both `http_error_rate_pct` (in-flight) and `total_error_rate_pct` (including failed connects).
- **Honest throughput:** `ok_rps = ok_requests / max(0.001, last_done_ts - first_measure_send_ts)`.
- **3x repeated trials** for staged concurrency (`50, 100, 200, 500, 1000, 2000, 3000` VUs) and scaling (`1w`, `2w`, `4w` Uvicorn, and `4` independent `ProactorEventLoop` processes), reporting **all runs**, mean, min/max, and spread.
- **Six distinct workloads:**
  - A. Hot-cache Zipf (top 1,000 prewarmed codes — reproduces historical setup for direct comparison).
  - B. True uniform random across **all 100,000** records + Zipf across **all 100,000** records (`prewarm=0`).
  - C. Cold-cache stampede (`200` simultaneous barrier-synchronized misses on 1 cold key) + cold Zipf (`10,000` uncached keys, `prewarm=0`).
  - D. URL creation (`POST /api/links` single at `c=25` + `POST /api/links/bulk` 100 items at `c=10`).
  - E. Mixed workload (`80%` redirect, `5%` 404, `5%` link stats, `5%` create, `5%` analytics summary) with rate limiter **ON** (`TRUST_PROXY_HEADERS=true`) + explicit 429 enforcement check.
  - F. Expiration cleanup worker test (25 expired + 25 active prewarmed links, 1s worker interval).
- **Process-tree & host monitoring:** tracks recursive child PIDs (`psutil`) for server CPU% (`0–800%` sum across 8 logical cores plus normalized `0–100%` machine share), total system CPU%, RSS MB, and load-generator CPU%/RSS MB.
- **Sustained soak & DB persistence proof:** runs `180s` (`12 x 15s` slices at `c=200`), drains the analytics buffer to `queue_depth == 0` and `enqueued - flushed - dropped == 0` before Windows `TerminateProcess` (since `Popen.terminate()` skips FastAPI `lifespan` shutdown on Windows), then directly queries SQLite `SUM(clicks)` and `COUNT(click_events)`.

## 5. Known Audit Limitations

- **Suite B (PostgreSQL 16 + Redis 7 + Docker Compose + Nginx) is BLOCKED / NOT VERIFIED** in this environment because `docker`, `docker-compose`, `psql`, `postgres`, `redis-server`, `redis-cli`, `memurai`, `k6`, `nginx`, `node`, and `npm` are not installed.
- **Soak duration:** `180s` (3 min) instead of 15–30 min due to interactive session time budget.
- **Co-located generator & server:** Both run on the same 8-core ARM64 Windows laptop (`15.61 GB` RAM), so generator CPU competes with server CPU at high RPS.
- **`ops/stats` warmup window:** For stages with `warmup_s > 0`, `cache_hit_pct` and `db_selects_delta` span `[warmup + measure]` while `ok_requests` counts `[measure]` only (flagged by `ops_window_includes_warmup: true` in raw JSON/CSV).
- **Locust monkey-patch warning:** Importing `locust` after `redis.asyncio` logs a gevent `MonkeyPatchWarning`; headless Locust subprocess runs separately cleanly.
- **`TreeMonitor` bug in primary run (fixed & spot-checked):** In `audit_runner.py`'s initial run, `_run()` called `_proc_tree_snapshot()` every 0.4s tick, creating fresh `psutil.Process` objects and resetting `cpu_percent(interval=None)` to `0.0%` (`sys_cpu_pct`, `gen_cpu_pct`, and `server_peak_rss_mb` remained accurate). Fixed in `audit_runner.py` and re-measured for `1w c=500`, `4p c=2000`, and `4p c=3000` in [followup_cpu_and_locust.json](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/raw_logs/followup_cpu_and_locust.json).
- **Per-worker `/api/ops/stats` counters:** `scale_2w_c1000_t1` reported `db_selects_delta = -136` because `before_ops` and `after_ops` hit two different Uvicorn workers, each holding its own local in-memory counter. Multi-worker DB `SELECT` deltas must be scraped via Prometheus multiprocess mode or Postgres `pg_stat_statements`.
- **Large historical logs referenced in place (not duplicated):** `scratch/baseline_v2_err.log` (107.7 MB), `scratch/baseline_v2_out.log` (201.0 MB), `scratch/opt_multi4_v2_out.log` (6.8 MB), and `scratch/opt_cluster4_v3.db-wal` (493.4 MB) remain preserved in the session scratch directory.
