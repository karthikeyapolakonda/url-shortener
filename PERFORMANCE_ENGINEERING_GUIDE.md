# Performance Engineering Guide — Stub URL Shortener (`v3.0.0`)

> **Measurement Boundary:** Every measured throughput/latency figure below comes from an **isolated single-host Windows 11 ARM64 testbed** (Snapdragon X X126100, 8 cores, `15.61 GB` RAM, Python `3.12.10`) running **SQLite 3 (WAL mode) + `memory://` Redis emulation**. Real **PostgreSQL 16 / Redis 7 / PgBouncer / Nginx / distributed Locust** runs are currently **`BLOCKED`** (no WSL2/Docker on host).

---

## 1. Optimization Methodology

1. Establish reproducible baseline (separate raw `asyncio` TCP vs Locust `gevent` HTTP).
2. Always profile **both** server PID(s) and load-generator CPU/RSS via `psutil`.
3. Inspect with `cProfile` and `EXPLAIN QUERY PLAN` before touching code.
4. Apply one minimal change per experiment; keep correctness/durability invariants untouched.
5. Add regression tests and re-run identical workloads.

---

## 2. Four Verified Optimization Experiments

| Exp | Bottleneck Diagnosed | Minimal Change | Before | After | Gain / Trade-Off |
|---|---|---|---|---|---|
| **Exp 0** *(prior)* | FastAPI DI/routing cost ~85% of CPU (~944 calls/req) on redirects | `FastRedirectASGIMiddleware` + pre-bound Prometheus handles + sampled LRU promotion | Full FastAPI stack | `~43.2` Python calls/req (L1 hit) | Peak **`9,467.6 RPS`** (`c=100`, `p95=14.24 ms`) |
| **Exp 1** | `cProfile` showed SQLAlchemy ORM `AsyncSession` overhead (`2,011.1` calls/req; `73%` in `state_changes._go` / `greenlet_spawn`) on durable outbox writes | Core `insert(AnalyticsOutbox.__table__)` inside `engine.begin()` | `c=250`: `197.7 accept/s`, `p95=1,133.9 ms` (`603,336` calls/300) | `c=250`: `430.8 accept/s`, `p95=678.6 ms` (`551,435` calls/300) | **`2.18×`** throughput, per-event `COMMIT` preserved |
| **Exp 2** | `GET /api/analytics/breakdown` executed 6 `JOIN` + `GROUP BY` full scans (`742.5 ms` standalone on `106K` rows), auto-stopping `mixed_c250` | Bounded `OrderedDict` LRU+TTL (`10 s`) + singleflight in `AnalyticsService.get_breakdown()` | `mixed_c100`: `176.9 RPS` (`p50=3,900 ms`); `mixed_c250`: `FAIL 183.5 RPS` (`p50=6,400 ms`) | `mixed_c100`: **`479.4 RPS`** (`p50=18 ms`); `mixed_c250`: **`PASS 569.8 RPS`** (`p50=27 ms`, redir `p95=900→110 ms`) | **`+171.1%` / `+210.5%`**; trade-off: `10 s` staleness, per-process cache |
| **Exp 3** | Uncached `X-API-Key` auth (2 DB checkouts/req) | Pre-compiled Core `SELECT ... JOIN` via `read_engine.connect()` | `c=100`: `94.9 RPS` | `c=50`: med `121.5 RPS`; `c=100`: med `111.8 RPS` (bimodal) | Modest gain; `100%` instant revocation preserved |
| **Exp 4** | Per-call SQL compilation overhead remaining in `Exp 1` outbox writer | Module-level pre-compiled `_OUTBOX_INSERT_STMT` with `bindparam` | `Exp 1` `c=250`: `430.8 accept/s`, `p95=678.6 ms` | `c=250`: **`575.7 accept/s`**, **`p95=363.4 ms`** (`436,835` calls/300, **`-27.6%`** vs baseline) | **`2.91×`** vs baseline; `c=100` `p95: 510.6 → 125.3 ms` (**`-75.5%`**) |

---

## 3. Catching the Load-Generator Bottleneck

On anonymous L1 redirects, Locust `gevent` / `requests` plateaued at **`1,788.5 RPS`** (`85–91%` generator CPU) while Uvicorn sat idle at **`39–42%` CPU**. Switching to raw `asyncio` TCP keep-alive exposed the real server ceiling: **`9,467.6 RPS`** (`5.29×` higher) at `c=100`, sustaining **`4,707.8 RPS`** at `c=1,000` (`p95=399.58 ms`, `0%` errors), and saturating at `c=5,000` (`1,139/5,000` live sockets, `38.61%` TCP errors).

---

## 4. What to Profile Next on Real PostgreSQL 16 + Redis 7

1. `EXPLAIN (ANALYZE, BUFFERS)` on `links`, `analytics_outbox` (`FOR UPDATE SKIP LOCKED`), and `click_events` breakdowns (`run_real_infra_validation.sh` Step 7b).
2. PgBouncer `SHOW POOLS;` (`cl_waiting`, `sv_active`) under distributed Locust `100 → 10,000` VUs.
3. Redis 7 `cache` hit ratio, eviction count, and AOF fsync latency on `redis-streams`.
4. Promote `get_breakdown()` cache to Redis L2 and evaluate sharing the request `AsyncSession` for `X-API-Key` auth once PG16 confirms contention.
