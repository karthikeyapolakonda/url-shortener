# Bottleneck Analysis — Stub URL Shortener (`v3.0.0`)

Every bottleneck below is backed by direct runtime measurements (`cProfile`, Locust endpoint breakdown, `psutil` dual-side server + generator sampling, or SQLite `EXPLAIN QUERY PLAN`) captured on isolated `127.0.0.1` SQLite WAL + `memory://` Redis.

---

## Rank 1 (Severe): `GET /api/analytics/breakdown` — 6× Full-Table `JOIN` + `GROUP BY` Scans

- **Measured symptom (baseline Locust `mixed_c100` / `mixed_c250`, `106,000` `click_events`):**
  - `mixed_c100`: `p50 = 3,900 ms`, `p95 = 7,600 ms`, `p99 = 7,890.3 ms`, server CPU avg **`285.5%`** (multiple SQLite threads scanning concurrently).
  - `mixed_c250`: `p50 = 6,400 ms`, `p95 = 9,600 ms`, triggered Locust emergency auto-stop (`p95 > 2,500 ms`).
- **Root cause (`backend/app/repositories/url_repository.py:658-707`):**
  Every request executed **6 separate queries**: `COUNT + COUNT(DISTINCT ip_hash)`, plus 5 separate `GROUP BY` queries (`referrer_domain`, `browser`, `os`, `device_type`, `country`), each joining `click_events` to `links`.
- **`EXPLAIN QUERY PLAN` & micro-benchmark on 106,000 rows:**
  - `OLD 6-scan`: **`742.5 ms`** per single request (with ~10 concurrent requests → `~7.4 s`, matching Locust `p95 = 7.6 s`).
  - `NEW 1-scan` (pulling 106K rows into Python `Counter`): `539.6 ms` (only `1.38×` faster — rejected because Python GIL + memory pull scales poorly on PostgreSQL!).
- **Fix applied (Experiment 2):** Bounded LRU+TTL (`10 s`, max `512` entries) + per-key singleflight coalescing in `AnalyticsService.get_breakdown()`. Reduced `mixed_c100` `breakdown` p50 from **`3,900 → 18 ms`** (`-99.5%`) and lifted overall RPS `+171%` (`c=100`) / `+210.5%` (`c=250`).
- **Remaining gap:** On a cold miss every `10 s` per replica, the 6-scan query still runs (`~590–1,400 ms` on 106K rows under mixed load). Next step for multi-replica prod: move breakdown caching to Redis L2 or maintain pre-aggregated hourly dimension rollups.

---

## Rank 2 (High): Durable `outbox` Per-Click ORM Session & Single-Writer Lock

- **Measured symptom (baseline `cde_results.json` & `profile_results.json`):**
  - `ANALYTICS_OUTBOX`: `262.8 accept/s` (`c=50`), `203.4 accept/s` (`c=100`), `197.7 accept/s` (`c=250`, `p95 = 1,133.85 ms`, `p99 = 2,556.01 ms`).
  - `cProfile` (`300` events): **`2,011.1` Python calls/req**, **`903.15 ms`** total internal time (vs `43.2` calls/req, `32.7 µs/req` for `memory`).
  - Top cumulative hotspots: `sqlalchemy/util/concurrency.py:177(greenlet_spawn)` = `846 ms`, `sqlalchemy/orm/state_changes.py:93(_go)` = `659 ms` (`73%` of CPU!).
- **Fix applied (Experiment 1):** Replaced ORM `AsyncSessionLocal()` + `db.add(AnalyticsOutbox(...))` + `commit()` with Core `insert(AnalyticsOutbox.__table__)` inside `engine.begin()`. Kept full per-event `COMMIT` durability. Cut `cProfile` CPU time **`-40.2%`** (`903.15 → 540.21 ms`), removed `state_changes._go` from top 15 hotspots, and lifted `c=250` throughput **`2.18×`** (`197.7 → 430.8 accept/s`).
- **Remaining gap:** SQLite serializes disk `COMMIT`s across one writer, and real PostgreSQL `outbox` will hit WAL fsync / connection pool contention long before L1 redirects do. For `> 1K events/s` durable ingestion, use `ANALYTICS_BACKEND=streams` on dedicated AOF Redis 7 (with PG outbox as fallback) or pre-compile `_outbox_insert_stmt` with `bindparam`.

---

## Rank 3 (High): Single-Worker Python Event Loop Saturation & `memory` Analytics Backlog

- **Measured symptom (`core_results.json`):**
  - `HOT c=100` Trial 1 hit **`10,120.7 RPS`** (`q=9,501`, `rss=139.3 MB`), but under sustained 3-trial bursts `c=100 → 2,000`, `queue_depth` rose to **`187,501`** (`93.8%` of `200,000` cap), driving RSS **`139.3 → 438.9 MB`** (`~1.6 KB` per queued `PendingClickEvent`) and pulling median RPS down to `4,573.3` at `c=2,000` (`server_cpu = 99–113%` of 1 core).
  - At `c=5,000`, the 100%-saturated single event loop accepted only **`1,139 / 5,000`** sockets inside `10 s` (`38.61%` TCP errors).
- **Why:** Fast-path ASGI redirects (`43.2` Python calls/req) generate clicks faster than the in-process batch flusher (`6,131.1 process/s`) can write them to SQLite, so the background flush competes for the same single event loop while GC scans ~187K queued dataclass instances.
- **Note on `cProfile` (`memory` hot path, `2,000` calls, `65.46 ms`):**
  Top internal times: `build_click_event` (`8 ms`), `uuid4/__init__` (`6+2 ms`), `prometheus_client.inc` (`5+4 ms`), `enqueue` (`5 ms`), `asyncio.Queue.put_nowait` (`4 ms`), `get_cached_link` (`3 ms`). Very lean already (`32.7 µs/req` core logic).

---

## Rank 4 (Moderate): Uncached `X-API-Key` Double-Session Overhead

- **Measured symptom (`cde_results.json`):**
  - `GET /api/links?limit=10&include_total=false` with `X-API-Key`: `c=50` → `142.9 RPS` (`p95 = 523.14 ms`, `cpu = 116.7%`) · `c=100` → **`94.9 RPS`** (`p95 = 2,813.19 ms`, `cpu = 55.6%`).
- **Root cause (`backend/app/api/dependencies/auth.py:34-52`):**
  Opens a dedicated `AsyncSessionLocal()` for `APIKey JOIN User`, then the route opens a **second** `AsyncSessionLocal()` via `Depends(get_db)`.
- **Why not cached here:** Existing regression test `test_api_key_auth_joins_user_and_throttles_last_used_at` explicitly asserts `10 SELECTs` for `10` calls (instant revocation without stale key caching). Better future fix: reuse the single request `AsyncSession` between auth dependency and route handler (halving session checkouts without sacrificing instant revocation).

---

## Rank 5 (Measurement / Infrastructure): Shared-Host Load Generator & Windows `mmap` RSS

1. **Locust `gevent`/`requests` bottleneck:** In `anon_c100/250/500`, Locust hit **`85.0–90.8%` CPU** while Uvicorn used only **`39.2–41.5%`**, capping Locust at `1,788.5 RPS` vs `9,467.6 RPS` median from raw `asyncio` TCP keep-alive.
2. **4-process scaling ceiling:** At 4 processes, the shared-host `asyncio` generator hit **`81.6–85.0%` CPU**, capping observed RPS at `8,271` while 4 workers used only `2.25` cores combined.
3. **5-minute stability RSS climb (`160.4 → 318.1 MB`):** Queue depth stayed flat (`0–407`), ruling out queue buildup. `backend/app/db/session.py:70-71` configures SQLite `PRAGMA cache_size=-128000` (`128 MB`) and `PRAGMA mmap_size=268435456` (`256 MB`), so OS-mapped resident pages for the growing `446,048`-row `click_events` DB explain the decelerating RSS climb. A true 30-min PostgreSQL/Redis soak on Linux is still required to confirm flat Python heap RSS.

---

## Rank 6 (Minor / Follow-up): Additional Verified Findings

- **Experiment 4 (`_OUTBOX_INSERT_STMT` precompiled with `bindparam`):** Cut Python calls/req from `2,011.1` (baseline) → `1,838.1` (Exp 1) → **`1,456.1` (Exp 4, `-27.6%`)**, lifting `outbox c=100` to **`471.0 accept/s`** (`p95 = 125.26 ms`) and `c=250` to **`575.7 accept/s`** (`p95 = 363.42 ms`, **`2.91×`** baseline!).
- **Experiment 3 (`X-API-Key` Core JOIN bimodal variance):** 3-trial checks gave `c=50`: `102.2–174.3 RPS` (med `121.5`) and `c=100`: `106.2–217.3 RPS` (med `111.8` vs `94.9` baseline) due to two separate `aiosqlite` `NullPool` checkouts per request (`auth.py` + `get_read_db()`). Next step on PG16: share one request-scoped connection/session or reuse pooled connections.
- **`outbox_claim_pending` index sort:** `EXPLAIN QUERY PLAN` showed `SEARCH analytics_outbox USING INDEX ix_analytics_outbox_status_retry` + `USE TEMP B-TREE FOR ORDER BY` because `id` is not the 3rd index column. Low priority unless outbox backlog exceeds tens of thousands of pending rows.
