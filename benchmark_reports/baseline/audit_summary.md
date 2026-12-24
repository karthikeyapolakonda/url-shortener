# Independent Performance Audit Summary

**Audit Date:** 2026-12-21 (`12:56–13:15 UTC`)
**Target:** `url-shortener-main/backend` (FastAPI `0.168.3`, Uvicorn `0.58.0`, SQLAlchemy `2.1.10`, **SQLite WAL + `memory://` Redis fallback**)
**Machine:** Windows 11 ARM64, Snapdragon X Oryon (`8` logical cores, `2956 MHz`), `15.61 GB` RAM, Python `3.12.10`
**Suite B (PostgreSQL 16 + Redis 7 + Docker + Nginx):** **BLOCKED / NOT VERIFIED** (`docker`, `docker-compose`, `psql`, `postgres`, `redis-server`, `redis-cli`, `memurai`, `k6`, `nginx`, `node`, `npm` are all missing).

---

## 1. Overall Credibility Assessment

The application's **core architecture is genuinely solid** (singleflight coalesced 200 simultaneous cold misses to 2 DB `SELECT`s / 199 coalesced; rate limiter returned exact `30` × `307` + `10` × `429`; expiration worker deactivated `25/25` expired links and invalidated caches).

However, the **previously headline benchmark numbers are NOT credibly reproducible as stated**, for five proven reasons:

1. **Peak RPS numbers were single 5-second outliers (1.9×–3.8× above 3× repeated means):**
   - Historical `single_fast_raw1` claimed `10,432 RPS` (`c=500`) and `9,317 RPS` (`c=2,000`). Across 3× repeated `Location`-validated trials, single-worker averaged **`2,726.1 ok_rps`** (`c=500`) and **`2,450.7 ok_rps`** (`c=2,000`).
   - Historical `cluster4_fast_agg` claimed `16,337 RPS` (`c=2,000`) and `11,570 RPS` (`c=3,000`). Across 3× trials (with `raw_sample=1.0`, full click logging), 4 independent processes averaged **`5,491.2 ok_rps`** (`c=2,000`) and **`6,021.4 ok_rps`** (`c=3,000`). (Note: isolated trials still spiked to `11,321.9 ok_rps` on `2w c=400` and `11,262.1 ok_rps` on `4w c=1000`, proving large laptop thermal/scheduler variance.)
2. **Synthetic `100.00%` cache hit rate:** Prewarm loaded `codes[:1000]` ordered by `clicks DESC`, and the hot-cache test sampled exclusively from `codes[:1000]` (`l1.misses = 0`). On **true uniform random across all 100K URLs**, cache hit fell to **`1.84%`** and throughput collapsed **10.4×** to **`294.1 ok_rps` (`p95 = 1,579.7 ms`)**.
3. **Measurement defects in `backend/loadtest/load_test.py`:** Failed TCP connects (`InitOSError`, `InitConnectionRefusedError`) were added to `total_requests` and divided by nominal `5.0s` — inflating `opt_cluster4_v3` `c=4,000` from **`16,369.0 ok_rps` to `16,643.6 RPS`** while hiding that **34.3% of VUs (`1,373/4,000`) never connected**. Redirect `Location` headers were never validated.
4. **Analytics persistence failure under sustained load (3-minute soak):** At `c=200` (`~3,010 ok_rps`) with `ANALYTICS_RAW_EVENT_SAMPLE_RATE=1.0` on SQLite WAL, raw `click_events` inserts drained at only `~1,720 events/s` (`430,000 / ~250s`). The `200,000`-item queue overflowed, **dropping `29,464` click events (`5.4%`)**, leaving **`85,000` unflushed in RAM** after a 25.2s drain attempt (`diff_vs_ok = -113,942`, `-20.9%`), and driving RSS monotonically from **`128.7 MB → 178.9 MB`**. Historical `opt_single_v2` also dropped `18,173` events and `opt_cluster4_v3` left `71,276` events (`45.2%`) unflushed on `:8011`.
5. **Infrastructure mismatch:** Zero historical benchmarks ever ran against PostgreSQL, Redis, Docker, or Nginx. "4 replicas" meant 4 isolated localhost OS processes sharing one SQLite file with no load balancer and separate `memory://` caches.

---

## 2. Re-Executed Suite A Results (All Runs Reported)

### A. Single-Worker 100K Hot-Cache Sweep (3× Trials, `Location`-Validated)

| Target VUs | Trials | Mean `ok_rps` `[min..max]` | Mean p50 / p95 / p99 (ms) | Peak RSS (MB) | `init_conn_errors` | HTTP Err % |
|---:|---:|---|---|---:|---:|---:|
| 50 | 3 | `3,471.7` `[3,173.4..3,853.3]` | `13.8 / 22.8 / 30.2` | `118.2` | `0` | `0.00%` |
| 100 | 3 | `3,557.8` `[2,685.7..4,404.2]` | `27.2 / 43.4 / 74.1` | `134.5` | `0` | `0.00%` |
| 200 | 3 | `3,059.2` `[2,998.7..3,172.5]` | `60.9 / 88.3 / 159.4` | `127.1` | `0` | `0.00%` |
| 500 | 3 | `2,726.1` `[2,646.0..2,824.3]` | `145.7 / 225.7 / 250.6` | `141.4` | `0` | `0.00%` |
| 1,000 | 3 | `2,346.2` `[2,232.7..2,460.9]` | `299.2 / 436.6 / 472.6` | `181.8` | `0` | `0.00%` |
| 2,000 | 3 | `2,450.7` `[2,225.5..2,618.8]` | `691.5 / 884.1 / 906.1` | `257.7` | `0` | `0.00%` |
| 3,000 | 2* | `2,743.1` `[2,271.2..3,215.1]` | `812.0 / 1,236.6 / 2,492.4` | `332.1` | **`368`** (`t2`) | `0.00%` |

*\*Trial 3 at `c=3,000` failed with `ConnectError: [WinError 10048]` (Windows ephemeral TCP port exhaustion).*
*Follow-up CPU spot check (`cpu_check_1w_c500`): `2,869.8 ok_rps`, `66.3%` CPU (`8.3%` of 8-core machine), `138.0 MB` RSS, `genCPU = 53.9%`.*

### B. Six Workloads + Functional Checks (100K Rows, Single Worker)

| Workload | VUs | `ok_reqs` | `ok_rps` | p50 / p95 / p99 (ms) | Cache Hit % | DB `SELECT`s | HTTP Err % |
|---|---:|---:|---:|---|---:|---:|---:|
| Hot Zipf top-1K (3× mean) | 200 | — | `3,059.2` | `60.9 / 88.3 / 159.4` | `100.00%`* | `~27` | `0.00%` |
| Cold Zipf 10K (`prewarm=0`) | 200 | `5,720` | `882.7` | `8.8 / 1,107.8 / 2,126.9` | `72.17%` | `1,331` | `0.00%` |
| Zipf ALL 100K (`prewarm=0`) | 200 | `7,259` | `1,108.6` | `5.9 / 961.1 / 1,806.5` | `72.80%` | `1,953` | `0.00%` |
| Uniform Random ALL 100K | 200 | `1,925` | **`294.1`** | `563.8 / 1,579.7 / 2,201.8` | **`1.84%`** | `2,408` | `0.00%` |
| Create Single (`POST /api/links`, RL ON) | 25 | `278` | `50.2` | `227.5 / 962.2 / 3,821.0` | — | `356` | `0.00%` |
| Create Bulk-100 (`POST /api/links/bulk`, RL ON) | 10 | `52` | `9.2` (`917` links/s) | `200.6 / 1,034.6 / 2,608.8` | — | `0` | `0.00%` |
| Mixed + Rate Limiter ON | 200 | `2,569` | `334.2` | `7.9 / 2,510.4 / 3,827.3` | `84.86%` | `1,335` | `0.00%` |
| Locust 2.48.0 (`codes[:5000]`, 12s) | 200 | `4,692` | `442.3` | `210 / 550 / 1,900` | — | — | `0.00%` |

- **Cold-cache stampede (`c=200` barrier-synchronized):** `200/200` valid `307`, `0` location mismatches, `db_selects = 2`, `singleflight_coalesced = 199` (**PASS**).
- **Rate-limit enforcement (`limit=30/min`):** `40` requests from 1 IP → `30` × `307`, `10` × `429` (**PASS**).
- **Expiration worker (`1s` interval):** `25/25` cleaned, `25/25` marked inactive in DB, expired → `25` × `404`, active → `25` × `307` (**PASS**).

### C. Scaling Comparison (`1w` / `2w` / `4w` Uvicorn vs. `4` Independent Processes, 3× Trials)

| Config | VUs | Mean `ok_rps` `[min..max]` | Scaling Eff. `(T_N / T_1) / N` | Mean p50 / p95 (ms) | Mean Total RSS | Notes |
|---|---:|---|---:|---|---:|---|
| `1w` | 400 | `3,399.4` `[2,827.2..3,906.5]` | `100.0%` | `88.6 / 126.7` | `142.1 MB` | Baseline |
| `2w` | 400 | `7,933.7` `[6,158.7..11,321.9]` | `116.7%` (`93.0%` median) | `49.8 / 78.2` | `242.1 MB` | 1 spike trial (`11,321.9`) |
| `4w` | 400 | `7,135.7` `[6,919.7..7,326.9]` | `52.5%` | `53.2 / 73.1` | `429.1 MB` | Clean |
| `4p` | 400 | `6,077.7` `[5,831.1..6,215.0]` | `44.7%` | `63.2 / 82.3` | `432.5 MB` | Isolated `memory://` caches |
| `1w` | 1,000 | `2,554.1` `[2,399.6..2,664.8]` | `100.0%` | `243.9 / 387.4` | `194.5 MB` | Baseline |
| `2w` | 1,000 | `3,475.7` `[3,308.1..3,634.2]` | `68.0%` | `121.1 / 169.9` | `250.6 MB` | **3 workers crashed** (`select()` 512 FD cap) |
| `4w` | 1,000 | `8,616.4` `[7,090.0..11,262.1]` | `84.3%` | `105.2 / 176.0` | `436.1 MB` | 250 FDs/worker stayed under 512 |
| `4p` | 1,000 | `5,675.6` `[5,373.3..6,024.2]` | `55.6%` | `145.0 / 198.1` | `486.3 MB` | Clean |
| `4p` | 2,000 | `5,491.2` `[5,436.4..5,549.4]` | `56.0%`* | `326.9 / 502.6` | `616.9 MB` | Follow-up: `127.2%` CPU (`31.8%/proc`) |
| `4p` | 3,000 | `6,021.4` `[5,007.4..8,031.2]` | `54.9%`* | `455.3 / 698.4` | `653.0 MB` | `112` `initErr` on `t3`; Follow-up: `121.1%` CPU (`30.3%/proc`) |

*\*Computed against Phase 1 `1w` means (`2,450.7` at `c=2,000`; `2,743.1` at `c=3,000`).*

### D. Sustained Soak (`180s` = `12 x 15s` @ `c=200`, Single Worker, `raw_sample=1.0`)

- **Throughput:** `3,010.0 mean ok_rps` `[2,764.1..3,386.9]`, mean `p95 = 93.1 ms`, `0.00%` HTTP errors, `0` location mismatches.
- **Memory growth:** `128.7 MB` (slice 1) → **`178.9 MB`** (slice 12) (`+50.2 MB` in 3 min due to queued `ClickEvent` backlog).
- **Analytics persistence check (post-drain SQLite query):**
  - `ok_redirects = 543,942`
  - `enqueued_delta = 515,000`, `dropped_delta = 29,464` (`515,000 + 29,464 = 544,464`, incl. ~522 slice-edge overlap)
  - `flushed_delta = 428,500`, `queue_depth_after_drain = 86,000` (25.21s drain timeout)
  - `db_click_delta = 430,000`, `db_event_delta = 430,000` (**`diff_vs_ok = -113,942`**, **`-20.9%` not persisted at stop**)

---

## 3. Evaluation of the 8 Proposed Resume Statements

| Proposed Resume Statement | Verdict | Safe on Resume? | Evidence / Environment / Recommended Accurate Wording |
|---|---|---|---|
| 1. "Tested with 3,000 concurrent connections" | **PARTIALLY VERIFIED** | **Yes (with qualifier)** | 3,000/3,000 held in `4p` `t1`/`t2` + follow-up (`112` failed on `t3`) and `s1` `t1` (`368` failed on `t2`, `WinError 10048` on `t3`). Say: *"Load-tested up to 3,000 concurrent keep-alive localhost connections (SQLite WAL + in-memory cache; 0% in-flight HTTP errors, intermittent OS connect errors at 3,000)."* |
| 2. "Achieved 11,570 RPS" | **CONTRADICTED** (3× mean) | **No** | Historical single 5s agg-only burst (`cluster4_fast_agg`). 3× repeated mean (`raw_sample=1.0`) was `6,021.4 ok_rps` (`[5,007..8,031]`). Do not cite `11,570`. |
| 3. "Achieved 16,337 peak RPS" | **CONTRADICTED** (3× mean) | **No** | Historical single 5s agg-only outlier (`cluster4_fast_agg`). 3× repeated mean at `c=2,000` was `5,491.2 ok_rps` (follow-up `6,324.0`). Do not cite `16,337`. |
| 4. "Achieved 17,976 RPS across four workers" | **NOT VERIFIED** | **No** | Came from an unarchived 200-URL run (`opt_multi4_v2`), no surviving JSON report, and `2w`/`4w` crashed >512 FDs/worker on Windows `SelectorEventLoop`. Current 4w 100K mean: `7,135.7` (`c=400`) / `8,616.4` (`c=1,000`). |
| 5. "Supported 50,000–80,000 concurrent real users" | **CONTRADICTED / SPECULATIVE** | **NO (NEVER)** | Pure speculative extrapolation from RPS. Real-user capacity depends on think time, WAN/TLS, real Postgres/Redis, and sustained analytics drain (which lost clicks at ~3K RPS on SQLite). |
| 6. "Achieved 0% errors" | **PARTIALLY VERIFIED** | **Qualify strictly** | `0.00%` *in-flight HTTP errors* in `c=50..2,000` hot/mixed tests, **but** TCP connect errors occurred at `c=3,000`, `16` DB lock `503`s in historical `opt_cluster4_v3`, and `29,464` dropped analytics events in 180s soak. Say: *"0.00% HTTP error rate on redirect sweeps up to 2,000 concurrent localhost connections."* |
| 7. "Reduced database SELECT queries by 97.1%–98.7%" | **PARTIALLY VERIFIED** | **Yes (with scope)** | Historical `97.1%`/`98.7%` mixed two separate runs (`keepalive` vs `execmany`). Under hot cache (`100K` DB), `SELECT`s truly fell from `~2,408` (random) / `~3,102` (DB-only) to `~27–90` (`>97%` reduction *for hot top-1K cached keys*), **not** for uniform random (`1.84%` hit). Qualify: *">97% fewer DB SELECTs under skewed hot-key Zipf workloads."* |
| 8. "Achieved 99.6%–99.95% cache hit ratio" | **PARTIALLY VERIFIED** | **Qualify strictly** | Only on narrow top-1K skewed/prewarmed subsets (`100%` synthetic when prewarm == sample; `99.6–99.95%` in `execmany` 5K-sample). Dropped to **`72.80%`** (Zipf across all 100K, `prewarm=0`) and **`1.84%`** (uniform random 100K). |

---

## 4. Key Charts

- [single_worker_rps_latency.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/charts/single_worker_rps_latency.svg)
- [workload_comparison.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/charts/workload_comparison.svg)
- [worker_scaling.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/charts/worker_scaling.svg)
- [soak_timeline.svg](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/charts/soak_timeline.svg)
