# Backend Engineering Interview Preparation Guide — Stub URL Shortener

Designed specifically for **Python / Backend Engineer fresher interviews (2028)**. Every answer below maps directly to real code and verified measurements in this repository — never bluff real PostgreSQL 16 / Redis 7 benchmark numbers that haven't executed yet.

---

## Architecture Snapshot (30-Second Pitch)

- **Stack:** FastAPI (`v3.0.0`, async Python `3.12+`), SQLAlchemy `2.1` async + Alembic, PostgreSQL `16` + PgBouncer (`transaction` mode, `NullPool`, statement caches disabled), dual Redis `7` (`redis-cache`: `allkeys-lru` vs `redis-streams`: `noeviction + AOF everysec`), Nginx `1.27`, Prometheus + Grafana, Next.js `16` frontend.
- **Hot redirect path:** Outermost pure-ASGI `FastRedirectASGIMiddleware` bypasses FastAPI routing & DI (~`43.2` Python calls/req on L1 hit) → bounded LRU+TTL L1 → L2 Redis (with Lua invalidation fencing) → singleflight Core `SELECT` → async analytics (`memory`, pre-compiled transactional `outbox`, or Redis `streams` with `XAUTOCLAIM` + DLQ).
- **Verified local numbers (SQLite WAL + `memory://`, always state this upfront!):** `9,467.6 RPS` (`c=100`, `p95=14.24 ms`), `4,707.8 RPS` (`c=1,000`, `p95=399.58 ms`, `0%` err), `1` DB `SELECT` across `1,000` synchronized cold requests, `3,474.2 links/s` bulk create, `575.7/s` durable outbox (`c=250`, `+191.2%` after pre-compiled Core `INSERT`), `+210.5%` mixed Locust RPS (`183 → 570`) after breakdown TTL+singleflight caching, `85/85` tests (`87.64%` coverage).

---

## 20 Challenging Project-Specific Interview Questions & Answers

### 1. Why did you write `FastRedirectASGIMiddleware` instead of using a normal FastAPI route?
Profiling showed FastAPI's router matching, Pydantic query parsing, and dependency injection (`Depends`) consumed ~`85%` of CPU per redirect (~`944` calls/req). Handling unprotected single-segment `GET /{short_code}` directly in pure ASGI with pre-encoded security headers cut L1-hit execution to **`43.2` Python calls/req (`~32.7 µs` core logic)** while keeping rate limiting, caching, analytics, and `/api/*` routing untouched. Password-protected links and non-GET paths fall straight through to FastAPI.

### 2. How do you prevent a cache stampede (thundering herd) on a viral cold link?
`resolve_link_singleflight()` stores an `asyncio.Future` per `short_code` in `_inflight_lookups`. The first miss ("leader") runs `fetch_redirect_target_core()` (bypassing ORM `AsyncSession` hydration); concurrent misses await `asyncio.shield(future)`. Crucially, the leader calls `future.set_result(entry)` right after populating L1 — **before** awaiting the slower L2 Redis `SET`. Across `100`, `250`, `500`, and `1,000` synchronized TCP clients on fresh keys (`CACHE_PREWARM_LIMIT=0`), this produced **exactly `1` DB `SELECT`** at every tier.

### 3. How do you prevent stale cache resurrection when a link is deleted mid-flight?
Two defenses work together: (1) **Local epoch guard** (`_l1_epochs` + bounded `_l1_epoch_floor`, max `50,000` entries): if an invalidation bumps the key's epoch while `loader()` is awaiting the DB, the leader refuses to write L1 or L2 (`_singleflight_fenced_skips`). (2) **Atomic Redis Lua fencing**: `delete_and_fence` deletes `url:v1:link:{code}` and sets `url:v1:fence:{code}` (`15 s` TTL); cold fills call `_SET_IF_UNFENCED_LUA`, which aborts if the fence exists. Update routes use pure delete-on-write (no trailing `cache_link`).

### 4. Why run TWO separate Redis instances (`redis-cache` and `redis-streams`)?
If cache and Streams shared one Redis with `allkeys-lru`, a traffic spike of hot URLs could **evict unacknowledged click-analytics Stream entries** (silent data loss). Conversely, running `noeviction` on the cache would cause cache writes to fail with `OOM` errors. Separating `redis-cache` (`allkeys-lru`, no persistence) from `redis-streams` (`noeviction`, `appendonly yes`, `appendfsync everysec`) isolates failure domains and memory policies cleanly.

### 5. What happens when `asyncpg` talks to PgBouncer in `transaction` pooling mode?
In transaction pooling, two consecutive transactions on the same logical client can be routed to **different** PostgreSQL backend connections. Prepared statements live on the backend session, causing `DuplicatePreparedStatementError` or missing-plan errors. In `app/db/session.py`, `DB_USE_PGBOUNCER=true` sets `statement_cache_size=0`, `prepared_statement_cache_size=0`, randomizes `prepared_statement_name_func` (`__asyncpg_{uuid4()}__`), and sets `DB_USE_NULL_POOL=true` so SQLAlchemy doesn't double-pool on top of PgBouncer.

### 6. How did you size your PostgreSQL + PgBouncer connection pool?
With `2` API replicas × `4` workers = `8` Uvicorn workers plus `3` background workers, naive per-worker pools (`20` each) would request `220` connections and saturate `max_connections=200`. Instead, PgBouncer caps backend connections at `default_pool_size=60 + reserve_pool_size=10 = 70 << 197` usable connections (reserving `3` superuser slots), while `max_client_conn=500` multiplexes app clients cleanly.

### 7. Why did you add a dedicated one-shot `migrate` service in Docker Compose?
Running `alembic upgrade head` in API startup creates race conditions when `2+` replicas boot simultaneously (DDL lock contention or duplicate revision errors). The `migrate` service runs directly against `postgres:5432` (`DB_USE_PGBOUNCER=false`, `restart: "no"`), and API/workers declare `depends_on: migrate: condition: service_completed_successfully`.

### 8. Compare your three analytics backends (`memory`, `outbox`, `streams`) and their trade-offs.
- `memory`: Bounded `asyncio.Queue(200_000)`, adaptive batching (`500→2,000`), **`10,549 accept/s`**, `6,131 process/s` — fastest, **zero crash durability** on `SIGKILL`.
- `outbox`: Writes every event to `analytics_outbox` with disk `COMMIT` before returning `307`, no Redis required, **`575.7 accept/s`** on SQLite (`c=250`), **verified `500/500` hard-kill recovery** — trades write latency for durability.
- `streams`: Redis `XADD` → `XREADGROUP` → DB commit → `XACK` only after commit, `XAUTOCLAIM` crash recovery, DLQ, falls back to `outbox` on Redis failure under `durable` policy. Best balance at scale (validated via CI/unit emulation; real Redis 7 load bench still `BLOCKED` locally).

### 9. How do you guarantee at-least-once analytics never double-count clicks?
Every event gets a unique `event_id` (`uuid4().hex`). `persist_events_idempotently()` executes a positional parameterized multi-row `INSERT INTO click_events (...) VALUES (...) ON CONFLICT (event_id) DO NOTHING RETURNING event_id` (`500`/chunk) inside a transaction. Only `event_id`s actually returned as newly inserted increment `links.clicks` and upsert hourly `click_rollups` — so retries, replays, and `XAUTOCLAIM` recoveries are strictly idempotent.

### 10. Explain the `in_flight_count` reconciliation bug you found and fixed.
During `cde` (`71` events) and the 5-minute stability run (`13` events), polling `queue_depth == 0` right after `queue.get()` popped the final batch made `reconciliation()` briefly show `accepted > persisted + pending` while `_persist_memory_batch()` was still committing. Adding `_in_flight_count` (incremented before DB flush, decremented in `finally:`) and including it in `pending_count` keeps `unexplained_loss == 0` at every instant — verified deterministically using an `asyncio.Event` barrier.

### 11. Why did `GET /api/analytics/breakdown` collapse `mixed_c250` to `p95 = 9.6 s`, and why didn't you just pull rows into Python?
Each request fired **6 separate `JOIN links` + `GROUP BY` scans** over `106K` `click_events` rows (`742.5 ms` standalone; ~`10` concurrent → `~7.4–9.6 s`, `285.5%` CPU, triggering Locust auto-stop). I micro-benchmarked a single-pass Python `Counter` scan first: it only improved `1.38×` (`539.6 ms`) while pulling unbounded rows into Python memory. Instead, I added a **bounded `OrderedDict` LRU+TTL (`10 s`, max `512`) + singleflight cache** in `AnalyticsService.get_breakdown()`: `mixed_c250` jumped from `FAIL` (`183.5 RPS`) to **`PASS` (`569.8 RPS`, `+210.5%`)**, `breakdown` `p50` dropped `6,400 → 27 ms`. Trade-off: up to `10 s` staleness and currently process-local (Redis L2 is next for multi-replica prod).

### 12. How did you speed up durable `outbox` writes by `2.91×` without weakening durability?
`cProfile` showed `2,011.1` calls/req on `outbox`, with `73%` of CPU in SQLAlchemy ORM `state_changes._go` / `greenlet_spawn`. Exp 1 replaced ORM `AsyncSession` with Core `insert()` inside `engine.begin()` (`-40.2%` CPU, `c=250: 197.7 → 430.8/s`). Exp 4 pre-compiled `_OUTBOX_INSERT_STMT` with `bindparam(...)`, cutting Python calls **`-27.6%`** (`603K → 436K` / 300 events) and lifting `c=250` to **`575.7 accept/s` (`p95 = 363.4 ms`)** — still immediately `COMMIT`ting every event before returning `307`.

### 13. Why didn't you cache `X-API-Key` lookups in L1 memory?
An API key must be **immediately revocable** on compromise (`DELETE /api/auth/api-keys/{id}` or rotation). Caching keys in process-local L1 without distributed invalidation creates a revocation window across replicas. Instead, I kept the DB lookup on every request (verified by `test_api_key_auth_joins_user_and_throttles_last_used_at`) and switched to a compiled Core `JOIN` (`read_engine.connect()`), honestly reporting the bimodal `aiosqlite` `NullPool` variance (`102–217 RPS`).

### 14. How did you discover `X-Forwarded-For` spoofing and fix it?
Nginx and Render append the real peer IP to the **right** (`$proxy_add_x_forwarded_for`), while the original code read `parts[0]` (leftmost, client-spoofable). An attacker could rotate `X-Forwarded-For: 1.2.3.4` to bypass IP rate limits infinitely. Added `TRUSTED_PROXY_HOPS` (default `1`) and shared `extract_client_ip()` reading `parts[-hops]`.

### 15. Why does your rate limiter use a Redis Lua script instead of `INCR` + `EXPIRE`?
Separate `INCR` and `EXPIRE` commands aren't atomic: if the client crashes or loses connectivity between them, the key lives forever (permanent user lockout!). A single Lua `EVAL` executes `INCR`, sets `EXPIRE` when count `== 1`, and returns `(count, ttl)` atomically. Verified locally (`200:200, 429:200` on `400` concurrent hits) and across 2 OS processes in CI (`800` unique counts `1..800`).

### 16. How did you prove Locust itself was the bottleneck on anonymous redirects?
I sampled **both** the Uvicorn child worker PID (skipping the Windows `.venv` launcher stub!) and the Locust `gevent` PID with `psutil`. During `anon_c100/250/500`, Locust sat at **`85.0–90.8%` CPU** while Uvicorn idled at **`39.2–41.5%`**, capping Locust at `1,788.5 RPS`. Raw `asyncio` TCP keep-alive hitting the exact same server achieved **`9,467.6` median RPS** (`srv_cpu = 113%`, `gen_cpu = 51%`) — proving the Locust single-process generator was saturated, not FastAPI.

### 17. Why did RSS grow from `160 MB` to `318 MB` during your 5-minute stability run even though queue depth was near `0`?
Two reasons to check before crying "memory leak!": (1) `queue_depth` stayed bounded at `0–407`, ruling out queue buildup; (2) `app/db/session.py` sets SQLite `PRAGMA cache_size=-128000` (`128 MB`) and `PRAGMA mmap_size=268435456` (`256 MB`). As `446,048` `click_events` rows grew the SQLite file on disk, memory-mapped file pages counted inside process RSS (notice growth decelerated: `+95 MB` in the first `90 s`, `+63 MB` in the next `210 s`). Still, I mark it `WARNING` until a `30–60 min` PostgreSQL 16 run (where DB buffers live outside Python) confirms flat heap RSS.

### 18. Why did your `c=5,000` test fail with `38.61%` TCP errors while `exit_code` was `null`?
The server didn't crash. At `c=5,000`, the single-core Python event loop was already `99.3%` saturated, so only **`1,139 / 5,000`** TCP `open_connection()` handshakes completed inside the `10 s` timeout (`3,861` client-side timeouts = `38.61%`). This demonstrates why *configured virtual users* ≠ *live accepted connections* ≠ *sustainable concurrency* (`1,000` at `p95 < 500 ms`).

### 19. How does your Locust framework prevent accidentally DDoSing production?
`environment_guard.py` fails closed before spawning any user: defaults to `LOADTEST_ENV=local`, rejects unknown/overlapping hosts, forbids staging `stress` without `CONFIRM_STAGING_STRESS=true`, and restricts `production` to explicit `ALLOW_PRODUCTION_LOAD_TEST=true`, HTTPS, `prod_smoke`/`smoke`, read-only `anonymous`, `MAX_CREATED_LINKS_PER_RUN=0`, `<= 5` users, `<= 1/s`, and `<= 60 s`. A watchdog auto-stops runs if error rate `> 5%`, `5xx >= 10`, or `p95` breaches emergency limits — and actually caught and halted baseline `mixed_c250` cleanly while deleting all `450/450` test-owned links.

### 20. If traffic jumped 10× tomorrow on real PostgreSQL 16 + Redis 7, what would break first and what would you change?
1. **First bottlenecks:** Single-region cross-AZ RTT on Redis/DB misses, `analytics_breakdown` cache misses running 6 `JOIN` scans per replica every `10 s`, and `click_events` table bloat from raw writes + `UNIQUE(event_id)` index growth.
2. **Next engineering steps:** (a) Run the real PG16 + dual Redis 7 + distributed Locust suite to get true prod-like baselines; (b) replace `breakdown` process-local cache with **Redis L2 + pre-aggregated hourly dimension rollups** (eliminating raw `click_events` scans entirely); (c) partition `click_events` monthly by `occurred_at` and archive old partitions; (d) put a CDN/Edge Worker cache in front of immutable redirects (with short TTL + purge API on updates/deletes) and scale stateless API replicas horizontally behind L7 load balancing.
