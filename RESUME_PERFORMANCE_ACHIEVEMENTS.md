# Resume-Ready Performance Achievements — Stub URL Shortener

> **Scope & Verification Caveat (ALWAYS keep ready for interviews):**
> All capacity numbers below were verified on an **isolated single-host Windows 11 ARM64 laptop** (Snapdragon X X126100, 8 cores, `15.61 GB` RAM, Python `3.12.10`) running **SQLite 3 (WAL mode) + `REDIS_URL=memory://` in-process emulation** — **NOT** PostgreSQL 16, Redis 7, PgBouncer, Nginx, or distributed multi-host load generators. As of **Phase 12 (`2026-12-25`)**, live PostgreSQL 16 / Redis 7 / PgBouncer / Nginx / distributed Locust benchmarks remain **`BLOCKED`** (WSL2 and Docker Desktop are not installed on this Windows 11 Home ARM64 host). Do **not** label these results "production-scale", "enterprise-grade", or "millions of users", and do **not** claim PostgreSQL/Redis throughput until `run_real_infra_validation.sh` executes on real PG16 + Redis 7.

---

## A. Conservative Resume Bullet (Strictly Verified, Zero Extrapolation)

> Built and benchmarked an asynchronous FastAPI URL shortener with two-tier caching, per-key singleflight coalescing, and durable analytics; on an isolated single-host SQLite WAL / in-memory Redis testbed, sustained **4,708 req/s at 1,000 concurrent keep-alive connections (`p95 = 399.6 ms`, `0%` errors)**, eliminated cache stampedes (**1 DB `SELECT` across 1,000 synchronized cold requests**), and improved mixed-workload Locust throughput by **210.5% (`183 → 570 req/s` at 250 virtual users)** via bounded TTL+singleflight breakdown caching.

---

## B. Strong Engineering Resume Bullet (Scalability, Profiling & Reliability)

> Engineered and load-tested a FastAPI URL-shortening platform with L1/L2 cache fencing, atomic Lua rate limiting, Redis Streams / transactional outbox analytics, and a fail-closed Locust suite (`9` HTML reports, `85` pytest tests / `87.64%` coverage). Diagnosed bottlenecks via `cProfile`, `EXPLAIN QUERY PLAN`, and dual-side CPU profiling: switched durable outbox writes to pre-compiled Core `INSERT` (**`-27.6%` Python calls, `2.91×` throughput at `c=250` [`197.7 → 575.7/s`, `p95: 1,134 → 363 ms`]**) and added bounded singleflight+TTL analytics breakdown caching (**`p50` `6,400 → 27 ms`, `+210.5%` mixed RPS at 250 users**), while documenting exact single-worker (`4.7K–9.5K RPS`), bulk-write (`3,474 links/s`, `0.03` queries/link), fault-injection (`500/500` outbox hard-kill recovery, dead-socket Redis fail-open + `503` readiness), and 5-minute stability (`446K` redirects, `0` errors) limits.

---

## C. Interview-Ready Technical Explanation

### 1. Architecture & Test Methodology
- **Hot redirect path:** Pure-ASGI `FastRedirectASGIMiddleware` bypasses FastAPI routing/dependency overhead (`~43.2` Python calls/req on L1 hit), checks bounded LRU+TTL L1 → L2 Redis with `delete_and_fence` stale-fill protection → singleflight Core `SELECT` on miss, then emits analytics via `memory`, durable transactional `outbox`, or Redis `streams` (with `XAUTOCLAIM` recovery and DLQ).
- **Testing rigor:** Separated **Locust external HTTP runs** (`loadtest/locust/`, fail-closed `environment_guard.py`, secret redaction, automatic emergency stop, 8 HTML reports) from **raw `asyncio` TCP keep-alive sweeps** (`3` trials × `20K` reqs/stage) and **synchronized TCP barrier stampede tests** (`100`, `250`, `500`, `1,000` clients, `CACHE_PREWARM_LIMIT=0`, zero flushes). Always measured **both** server child worker PID(s) and load-generator CPU/RSS via `psutil`.

### 2. Real Bottlenecks Found (and Fixed)
1. **Analytics breakdown fan-out (`mixed_c100/250`):** `GET /api/analytics/breakdown` ran 6 `JOIN links` + `GROUP BY` full-table scans per request (`742.5 ms` standalone on `106K` rows), saturating `285.5%` CPU (`p95 = 7.6–9.6 s`) and triggering Locust's auto-stop at 250 users. Micro-benchmarking proved Python-side streaming `Counter` only saved `1.38×`, so I implemented a **bounded `OrderedDict` LRU+TTL (`10 s`) + singleflight cache** (`AnalyticsService.get_breakdown()`): `mixed_c250` moved from `FAIL` (`183.5 RPS`) → `PASS` (`569.8 RPS`, **`+210.5%`**), `breakdown` `p50` dropped `6,400 → 27 ms` (`-99.6%`), and redirect `p95` dropped `900 → 110 ms`.
2. **Durable outbox ORM overhead:** `cProfile` revealed `2,011.1` Python calls/req (`603,336` / 300 events) with `73%` of CPU in SQLAlchemy ORM `state_changes._go` / `greenlet_spawn`. Replacing ORM `AsyncSession` inserts with pre-compiled Core `insert(AnalyticsOutbox.__table__)` (`bindparam`) inside `engine.begin()` preserved per-event `COMMIT` durability while cutting calls **`-27.6%`** (`1,456.1/req`), cutting `c=100` `p95` **`-75.5%`** (`510.6 → 125.3 ms`), and raising `c=250` throughput **`2.91×`** (`197.7 → 575.7 accept/s`, `p95: 1,134 → 363 ms`).
3. **Measurement honesty — catching the load generator:** On anonymous redirects, Locust `gevent`/`requests` capped out at **`1,788.5 RPS`** with **`85–91%` generator CPU** while Uvicorn sat at `39–42%`. Switching to raw `asyncio` TCP keep-alive exposed the real server ceiling: **`9,467.6` median RPS** (`c=100`, `p95=14.24 ms`) and **`4,707.8 RPS`** at `c=1,000` (`p95=399.58 ms`). At `c=5,000`, the saturated single event loop accepted only `1,139 / 5,000` sockets (`38.61%` TCP errors).
4. **Known trade-offs I can explain directly:**
   - Local tests ran on SQLite WAL + `memory://`, so real PostgreSQL 16 / Redis 7 / PgBouncer / Nginx / distributed Locust benchmarks are explicitly marked `BLOCKED` (wired in GitHub Actions CI instead).
   - `memory` analytics queued `187.5K` events under continuous `5–10K RPS` burst (`+300 MB` RSS), showing why real Redis Streams AOF or durable outbox backpressure matters.
   - Breakdown cache trades `10 s` staleness for `> 200×` faster repeat/concurrent reads and is currently per-process (moving to Redis L2 is the natural multi-replica step).
   - `X-API-Key` auth intentionally avoids caching keys (`100%` instant revocation), costing a second DB session checkout per call (`94.9–142.9 RPS`); sharing the request `AsyncSession` would halve that without weakening revocation.
