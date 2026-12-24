# Real Concurrency Benchmark Report

> **Environment honesty statement:** All measurements below ran on **isolated localhost (`127.0.0.1`) Uvicorn (1 worker), temp SQLite WAL, and `REDIS_URL=memory://` Redis emulation** on Windows 11 Home ARM64. **Do NOT label these numbers as PostgreSQL 16, real Redis 7, PgBouncer, Nginx, or Render Free results.** Live Render/Neon/Upstash deployments received zero stress-test traffic.

---

## 1. Exact Test Environment

| Property | Value |
|---|---|
| OS | Microsoft Windows 11 Home Single Language, Build `26300` |
| CPU | `Snapdragon(R) X - X126100 - Qualcomm(R) Oryon(TM) CPU` (`8` logical cores) |
| RAM | `15.61 GB` |
| Python | `3.12.10` (`.venv`) |
| Key Libraries | `fastapi==0.168.3`, `uvicorn==0.58.0`, `SQLAlchemy==2.1.10`, `aiosqlite==0.22.1`, `asyncpg==0.32.0`, `redis==8.2.1`, `pydantic==2.14.4`, `httpx==0.29.0`, `pwdlib==0.4.2`, `PyJWT==2.15.1` |
| Server Flags | `uvicorn app.main:app --host 127.0.0.1 --port <ephemeral> --workers 1 --backlog 4096 --no-access-log --timeout-keep-alive 30` |
| Cache / Prewarm | `CACHE_ENABLED=true`, `L1_CACHE_ENABLED=true`, **`CACHE_PREWARM_LIMIT=0`**, `FAST_REDIRECT_ENABLED=true` |
| Rate Limit (Throughput Stages) | `RATE_LIMIT_ENABLED=false` (tested separately in Stage I with `RATE_LIMIT_ENABLED=true`) |
| Analytics (Throughput Stages) | `ANALYTICS_BACKEND=memory`, `ANALYTICS_DELIVERY_POLICY=durable`, `ANALYTICS_BATCH_SIZE=500`, `ANALYTICS_ADAPTIVE_BATCH_MAX=2000` |
| CPU / RSS Measurement | Attached via `psutil.Process(proc.pid).children(recursive=True)` picking highest-RSS **real Python worker PID** (`11004` / `12212`), fixing the prior `.venv` launcher-stub bug (`6.3 MB` / `0.0%`). |
| Script & Raw JSON | `scratch/run_principal_bench.py` → `scratch/principal_bench_results.json` (in conversation artifact directory `40779d40-bb72-4ea4-80f9-8634c4e47c9e/scratch/`) |

**Command executed:**
```powershell
C:\Users\karth\.gemini\antigravity\scratch\url-shortener-main\backend\.venv\Scripts\python.exe `
  C:\Users\karth\.gemini\antigravity\brain\40779d40-bb72-4ea4-80f9-8634c4e47c9e\scratch\run_principal_bench.py
```

---

## 2. True Cold-Cache Stampede & Miss Scenarios (`CACHE_PREWARM_LIMIT=0`, Barrier-Synchronized TCP)

Previously, `cold_code` was accidentally prewarmed at startup (`CACHE_PREWARM_LIMIT=1000`), producing `0` SELECTs. This run disabled prewarming (`CACHE_PREWARM_LIMIT=0`), used brand-new never-requested DB rows, and released all `500` persistent HTTP/1.1 TCP connections simultaneously via an `asyncio.Event` barrier.

| Scenario | Concurrency | Statuses | Bad `Location` / TCP Err | RPS | p50 | p90 | p95 | p99 | Max | DB `SELECT` Δ | Coalesced Waiters | Worker CPU / RSS (`PID 11004`) |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **1 brand-new cold key** (`l1_miss=500, l1_hit=0`) | 500 | `307: 500` | `0 / 0` | **5,530.4** | 52.82 ms | 59.78 ms | 60.44 ms | 60.90 ms | 61.34 ms | **`1`** | **`499`** | `83.1%` / `133.0 MB` |
| **500 distinct cold keys** | 500 | `307: 500` | `0 / 0` | **512.0** | 609.93 ms | 881.57 ms | 922.17 ms | 937.65 ms | 959.82 ms | **`500`** | `0` | `85.7%` / `144.7 MB` |
| **10 cold keys (50 reqs/key)** | 500 | `307: 500` | `0 / 0` | **2,812.0** | 89.28 ms | 152.16 ms | 158.00 ms | 164.23 ms | 167.09 ms | **`10`** | **`490`** | `75.2%` / `177.6 MB` |

**Verdict:** Singleflight coalescing is **proven over real HTTP/1.1 TCP sockets**: `500` simultaneous requests to `1` uncached short code executed **exactly `1` SQL `SELECT`** and coalesced **`499` waiters** with zero errors.

---

## 3. Hot-Cache Redirects — 3-Trial Sweep (`60,000` Total Requests, `1,000` Warm Keys)

### Summary Medians (`0` TCP errors, `0` bad `Location`s, `0` DB `SELECT`s across all 12 trials)

| Concurrency | Reqs/Trial | Median RPS | Median p50 | Median p90 | Median p95 | Median p99 | Median CPU (`PID 11004`) | Median RSS |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 5,000 | **4,307.1** | 16.01 ms | 21.46 ms | 59.70 ms | 94.46 ms | `104.1%` | `143.2 MB` |
| 500 | 5,000 | **5,015.3** | 86.77 ms | 127.12 ms | 160.83 ms | 170.17 ms | `100.0%` | `186.8 MB` |
| 1,000 | 5,000 | **4,865.0** | 177.44 ms | 196.74 ms | 217.25 ms | 233.65 ms | `103.3%` | `239.6 MB` |
| 2,000 | 5,000 | **4,697.2** | 335.26 ms | 448.98 ms | 452.22 ms | 453.69 ms | `92.1%` | `323.4 MB` |

### All Individual Trials (No Cherry-Picking)

| Concurrency | Trial | RPS | p50 | p90 | p95 | p99 | Max | CPU % | RSS MB |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 1 | 5,291.5 | 16.01 | 21.46 | 42.96 | 87.99 | 88.46 | 103.4 | 151.8 |
| 100 | 2 | 4,251.6 | 13.61 | 20.69 | 59.70 | 144.99 | 563.81 | 105.3 | 143.2 |
| 100 | 3 | 4,307.1 | 17.86 | 27.09 | 84.82 | 94.46 | 95.21 | 104.1 | 136.5 |
| 500 | 1 | 4,888.9 | 67.70 | 75.35 | 77.80 | 825.73 | 979.16 | 100.0 | 175.7 |
| 500 | 2 | 5,075.2 | 86.77 | 162.53 | 168.17 | 170.17 | 830.91 | 98.5 | 186.8 |
| 500 | 3 | 5,015.3 | 92.39 | 127.12 | 160.83 | 162.03 | 163.03 | 106.2 | 188.3 |
| 1,000 | 1 | 4,418.8 | 177.44 | 253.76 | 256.15 | 976.03 | 1,057.67 | 98.6 | 230.4 |
| 1,000 | 2 | 4,865.0 | 180.16 | 190.76 | 191.61 | 193.86 | 964.91 | 104.6 | 239.6 |
| 1,000 | 3 | 5,305.5 | 170.12 | 196.74 | 217.25 | 233.65 | 881.34 | 103.3 | 244.2 |
| 2,000 | 1 | 5,125.7 | 335.26 | 359.28 | 374.47 | 375.54 | 375.88 | 92.1 | 323.4 |
| 2,000 | 2 | 4,697.2 | 340.09 | 448.98 | 452.22 | 453.69 | 454.13 | 107.3 | 322.4 |
| 2,000 | 3 | 4,363.1 | 259.65 | 572.88 | 573.71 | 575.40 | 575.87 | 91.8 | 334.1 |

---

## 4. Other Workloads (Mixed, Auth API, Writes, Rate-Limiting)

| Workload | Requests / Links | Statuses / Errors | Throughput | p50 | p95 | p99 | DB Queries | Worker CPU / RSS |
|---|---:|---|---:|---:|---:|---:|---:|---|
| **Mixed 80% hot / 20% cold** (`c=500`) | 1,000 | `307: 1000`, `0` err | **2,846.0 RPS** | 33.57 ms | 156.64 ms | 233.05 ms | `165` SELECTs | `149.9%` / `383.7 MB` |
| **Auth API `GET /api/auth/me`** (`c=50`) | 500 | `0` err | **243.6 RPS** | 184.94 ms | 230.69 ms | 454.73 ms | — | — |
| **Bulk create `5 × 100`** | 500 links | `0` err | **1,608.7 links/s** | — | — | — | **`15`** (`0.03`/link) | — |
| **Single create** (`c=50`) | 200 links | `0` err | **89.3 RPS** | 397.82 ms | 1,154.83 ms | 1,721.96 ms | — | — |
| **Rate-limited redirects** (`limit=500`, `c=200`) | 1,000 | **`307: 500, 429: 500`**, `0` TCP err | **5,893.4 RPS** | 30.71 ms | 38.84 ms | 41.01 ms | — | `90.8%` / `110.4 MB` (`PID 12212`) |

---

## 5. Before vs After Comparison (Earlier Run vs This Run)

| Measurement | Earlier Single-Run Script | This Run (Fixed Measurement) | Notes |
|---|---:|---:|---|
| `cold_code` `c=500` | `0` SELECTs, `0` coalesced (invalid — prewarmed!) | **`1` SELECT, `499` coalesced** (`CACHE_PREWARM_LIMIT=0`) | Now a genuine cold stampede |
| Hot `c=2000` RPS | `6,178.5 RPS` (1 trial, 10K reqs) | **`4,697.2` median RPS** (3 trials × 5K reqs; range `4,363.1–5,125.7`) | Reflects added cache-fencing check + shorter 5K trials + 3-trial variance |
| Worker CPU / RSS | `0.0%` / `6.3 MB` (invalid — `.venv` stub) | **`92–104%` / `133–384 MB`** (real child worker `PID 11004`) | Honest saturation & memory footprint |
| Crash recovery | `memory` queue only (no crash) | **`proc.kill()` hard-kill → `500/500` recovered in new process** | True disk durability via `ANALYTICS_BACKEND=outbox` |

---

## 6. Key Engineering Takeaways & Limitations

1. **Latency grows linearly with concurrency past 100 conns** (`16 → 87 → 177 → 335 ms` p50 at `~4.3–5.0K` RPS): classic **single-worker event-loop CPU saturation** (`~100%` of 1 core; `149.9%` during mixed stage reflects background SQLite/threadpool flush work). Scaling throughput linearly requires multiple workers/replicas.
2. **RSS growth (`133 MB → 384 MB`)** during sustained `memory` analytics bursts proves why production should offload ingestion to Redis Streams or transactional outbox with `ANALYTICS_WORKER_IN_PROCESS=false`.
3. **Not yet measured locally (BLOCKED):** PostgreSQL 16 + real Redis 7 + PgBouncer + Nginx multi-worker throughput, Redis command count, and PostgreSQL connection utilization require Docker/Linux (missing on host).
4. **Occasional `~0.8–1.0 s` max latency spikes** at `c=500–1000` correlate with Python GC / background `memory` analytics batch flushing on SQLite WAL on the same process.
5. **Single-trial sections:** Cold-stampede, mixed, auth API, single/bulk create, rate-limit, and crash-recovery stages ran 1 trial each; only hot-cache `c=100/500/1000/2000` ran 3 trials.
