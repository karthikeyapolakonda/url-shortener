# Stability Test Report — Stub URL Shortener (`v3.0.0`)

**Raw Evidence:** [stability_memory_300s.json](benchmark_reports/capacity/raw/stability_memory_300s.json) · Chart: [05_memory_vs_duration.svg](benchmark_reports/capacity/charts/05_memory_vs_duration.svg)  
**Environment:** Windows 11 `ARM64`, Snapdragon X X126100 (8 cores), `15.61 GB` RAM (`5.11 GB` free at start), `1` Uvicorn worker, `127.0.0.1`, SQLite 3 (WAL mode, `cache_size=-128000` [128 MB], `mmap_size=268435456` [256 MB]), `REDIS_URL=memory://`, `ANALYTICS_BACKEND=memory`, `delivery_policy="durable"`, `c=50` keep-alive connections (`20 ms` cooperative yield per request).

---

## 1. Stage Matrix

| Duration | Backend / Infrastructure | Status | Summary |
|---:|---|---|---|
| **5 min (`300 s`)** | `1w`, SQLite WAL + `memory://` (`c=50`, paced) | **WARNING** *(PASS latency/errors; RSS note below)* | **`446,061` redirects**, `0` TCP errors, `0` HTTP `5xx`, `1,454–1,529 RPS`, `p95 = 28.26–35.85 ms`, queue `0–407` |
| **15 min** | PostgreSQL 16 + dual Redis 7 | **BLOCKED** | Requires local Docker/WSL/PG16/Redis 7 |
| **30 min** | PostgreSQL 16 + dual Redis 7 | **BLOCKED** | Requires local Docker/WSL/PG16/Redis 7 |
| **60 min** | PostgreSQL 16 + dual Redis 7 | **BLOCKED** | Requires local Docker/WSL/PG16/Redis 7 |

---

## 2. Full 20-Window Time Series (`15 s` Sampling Intervals)

| Win | Elapsed (s) | Reqs | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Server CPU | Server RSS (MB) | Gen CPU | Gen RSS (MB) | Queue | TCP+5xx Err |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 15.0 | 21,895 | 1,457.7 | 6.09 | 31.69 | 45.38 | 60.6% | 160.4 | 20.4% | 67.4 | 0 | 0+0 |
| 2 | 30.0 | 21,886 | 1,459.9 | 5.58 | 32.76 | 49.49 | 63.4% | 183.9 | 20.1% | 66.0 | 243 | 0+0 |
| 3 | 45.0 | 22,592 | 1,507.9 | 4.69 | 28.26 | 44.36 | 67.6% | 206.5 | 18.2% | 66.2 | 0 | 0+0 |
| 4 | 60.0 | 22,499 | 1,501.4 | 4.71 | 31.08 | 41.29 | 74.4% | 219.9 | 18.2% | 66.0 | 0 | 0+0 |
| 5 | 75.0 | 22,634 | 1,513.4 | 4.58 | 33.83 | 44.52 | 77.0% | 226.6 | 17.9% | 66.0 | 5 | 0+0 |
| 6 | 90.0 | 22,690 | 1,510.9 | 4.20 | 32.65 | 44.00 | 77.7% | 255.1 | 17.5% | 66.2 | 195 | 0+0 |
| 7 | 105.1 | 22,499 | 1,500.0 | 4.09 | 28.58 | 45.28 | 76.2% | 255.4 | 15.2% | 66.0 | 194 | 0+0 |
| 8 | 120.1 | 22,337 | 1,491.3 | 4.04 | 32.30 | 42.30 | 75.7% | 252.1 | 13.1% | 66.0 | 31 | 0+0 |
| 9 | 135.0 | 21,876 | 1,463.3 | 4.30 | 35.85 | 44.29 | 79.0% | 262.8 | 15.7% | 66.1 | 407 | 0+0 |
| 10 | 150.0 | 21,804 | 1,454.1 | 4.12 | 33.26 | 47.02 | 78.1% | 269.8 | 14.4% | 66.1 | 211 | 0+0 |
| 11 | 165.0 | 22,191 | 1,480.7 | 4.09 | 30.74 | 42.70 | 79.8% | 283.1 | 15.6% | 66.0 | 402 | 0+0 |
| 12 | 180.0 | 21,854 | 1,459.7 | 4.09 | 31.32 | 45.70 | 79.1% | 276.7 | 13.1% | 66.1 | 256 | 0+0 |
| 13 | 195.0 | 22,476 | 1,498.0 | 4.09 | 31.56 | 45.80 | 82.3% | 280.1 | 14.6% | 66.2 | 232 | 0+0 |
| 14 | 210.1 | 22,377 | 1,484.9 | 3.92 | 30.32 | 48.71 | 82.7% | 300.7 | 14.5% | 66.0 | 109 | 0+0 |
| 15 | 225.0 | 22,142 | 1,486.4 | 3.86 | 34.16 | 49.42 | 80.1% | 277.3 | 11.4% | 66.0 | 251 | 0+0 |
| 16 | 240.1 | 22,859 | 1,522.7 | 3.69 | 30.03 | 40.70 | 77.8% | 286.4 | 12.6% | 66.2 | 110 | 0+0 |
| 17 | 255.0 | 22,031 | 1,470.8 | 3.98 | 33.74 | 47.83 | 82.5% | 311.9 | 13.4% | 66.2 | 141 | 0+0 |
| 18 | 270.1 | 22,484 | 1,498.9 | 3.94 | 33.54 | 45.31 | 81.8% | 303.2 | 12.8% | 66.0 | 125 | 0+0 |
| 19 | 285.0 | 21,994 | 1,472.2 | 3.82 | 32.81 | 45.30 | 79.2% | 293.0 | 12.9% | 66.2 | 119 | 0+0 |
| 20 | 300.0 | 22,941 | 1,529.1 | 3.91 | 29.10 | 42.48 | 82.9% | 318.1 | 12.3% | 66.1 | 60 | 0+0 |

---

## 3. Observations & Reconciliation Analysis

1. **Zero latency degradation:** `p50` actually improved slightly (`6.09 → 3.91 ms`), and `p95` stayed locked in `28.26–35.85 ms` across all `446,061` requests.
2. **Load-generator RSS completely flat:** `66.0–67.4 MB` over the entire `5` minutes.
3. **Server RSS trend (`160.4 → 318.1 MB`):** Decelerating (`+94.7 MB` in first `90 s`, `+63.0 MB` in final `210 s`) while `queue_depth` stayed bounded at `0–407`. Strongly consistent with SQLite's `PRAGMA mmap_size=268435456` (`256 MB`) + `cache_size=-128000` (`128 MB`) mapping the growing `446K`-row `click_events` table and `UNIQUE(event_id)` index into resident pages. **Still marked `WARNING`** because confirming zero Python heap leak requires a `30m–60m` PostgreSQL 16 run (where DB pages live in Postgres's process, not Python's!).
4. **CPU creep (`60.6% → 82.9%`):** Growing SQLite B-tree depth + `UNIQUE(event_id)` index maintenance + WAL checkpoints on `446K` rows.
5. **Drain reconciliation:** At `0.27 s` after stop, `accepted=446,061`, `flushed=446,048`, `db_clicks_delta=446,048`, `db_raw_events_delta=446,048`, `dropped=0`, `pending_outbox=0` (`13` events were popped from `asyncio.Queue` and in-flight inside `_persist_memory_batch()` during the poll — raw JSON records `zero_loss_verified: false`). Subsequent fix added `_in_flight_count` tracking to `analytics_buffer.reconciliation()` so future runs never exit prematurely while a batch commits (`test_memory_reconciliation_tracks_in_flight_batch` + `GRACEFUL_SHUTDOWN: 150/150 PASS`).
