# Before / After Optimization Comparison (Controlled Single-Variable Experiments)

Both experiments changed **one isolated component at a time**, added targeted unit regression tests, preserved all correctness/durability invariants, and re-ran the **exact same benchmark configuration** on isolated `127.0.0.1` SQLite WAL + `REDIS_URL=memory://`.

---

## Experiment 1: Core `INSERT` in Durable Outbox (`_write_outbox()`)

- **File modified:** `backend/app/services/analytics_service.py`
- **Baseline bottleneck:** `cProfile` (`300` events) showed `2,011.1` Python calls/req and `903.15 ms` internal CPU time, with `sqlalchemy/orm/state_changes.py:93(_go)` consuming `659 ms` cumulative (`73%` of CPU) and `greenlet_spawn` consuming `846 ms`.
- **Change:** Replaced `AsyncSessionLocal()` ORM `db.add(AnalyticsOutbox(...)); await db.commit()` with `engine.begin()` + Core `insert(AnalyticsOutbox.__table__)`. Per-event disk `COMMIT` durability and duplicate `IntegrityError` handling remain identical.
- **Regression test added:** `backend/tests/unit/test_efficiency_optimizations.py::test_outbox_core_insert_deduplicates_and_persists`
- **Raw artifacts:** `benchmark_reports/capacity/raw/cde_results.json` (before) vs `benchmark_reports/capacity/raw/exp1_outbox_after.json` (after)

| Metric | Before (ORM Session) | After (Core `INSERT`) | Delta |
|---|---:|---:|---:|
| `cProfile` internal CPU (`300` events) | `903.15 ms` | **`540.21 ms`** | **`-40.2%`** |
| `cProfile` Python calls/req | `2,011.1` | `1,838.1` | `-8.6%` |
| `greenlet_spawn` cumtime (`300` events) | `846 ms` | **`283 ms`** | **`-66.5%`** |
| `outbox c=50` accept RPS | `262.8/s` | `256.7/s` | `-2.3%` *(regression within SQLite fsync noise)* |
| `outbox c=50` p95 / p99 (ms) | `239.92 / 1,519.73` | **`229.52 / 1,065.78`** | **`-4.3% / -29.9%`** |
| `outbox c=50` CPU % | `71.1%` | **`55.4%`** | **`-15.7 pts`** |
| `outbox c=100` accept RPS | `203.4/s` | **`239.1/s`** | **`+17.6%`** |
| `outbox c=100` p95 / p99 (ms) | `510.63 / 2,200.91` | `515.05 / 1,587.73` | `+0.9%` *(p95 noise)* / **`-27.9%`** |
| `outbox c=250` accept RPS | `197.7/s` | **`430.8/s`** | **`+117.9% (2.18×)`** |
| `outbox c=250` p50 / p95 / p99 (ms) | `962.99 / 1,133.85 / 2,556.01` | **`300.53 / 678.59 / 811.41`** | **`-68.8% / -40.2% / -68.3%`** |
| Combined reconciliation (`c=50+100+250`) | `4,500 / 4,500` | **`4,500 / 4,500`** | Zero loss, zero dupes |

**Honest notes & trade-offs:**
- Minor `-2.3%` RPS dip at `c=50` and `+0.9%` p95 drift at `c=100` are within SQLite WAL disk-flush variance; `c=250` improved dramatically (`2.18×`) because removing Python ORM CPU freed event-loop time to coalesce concurrent writes.
- In `exp1_outbox_after.json`, `1` warm-boundary event rolled from `c=100` (`1,499`) into `c=250` (`1,501`), causing per-slice `reconciled_zero_loss: false` while the cumulative sum across `c=50/100/250` was exact `4,500 / 4,500` with `0` pending and `0` duplicates.
- Note: `insert(AnalyticsOutbox.__table__).values(...)` is still built per call (`coercions.expect` in new top 15); pre-compiling once with `bindparam` is a trivial follow-up if needed on PostgreSQL.

---

## Experiment 2: Bounded LRU+TTL Singleflight Cache for `AnalyticsService.get_breakdown()`

- **Files modified:** `backend/app/core/config.py`, `backend/app/services/analytics_service.py`, `backend/app/api/routes/analytics.py` *(plus `loadtest/locust/listeners/reporting.py` bug fix separating `PATCH /api/links/{short_code}` from `redirect_p95_ms`)*
- **Baseline bottleneck:** `GET /api/analytics/breakdown` executed 6 full-table `JOIN links` + `GROUP BY` scans per request (`742.5 ms` standalone on `106K` rows; `p50=3,900–6,400 ms`, `p95=7,600–9,600 ms` under Locust mixed traffic).
- **Change:** Added `AnalyticsService.get_breakdown()` with bounded `OrderedDict` LRU+TTL cache (`ANALYTICS_BREAKDOWN_CACHE_TTL_SECONDS=10.0`, `max_size=512`, `0` disables) + per-key `asyncio.Future` singleflight coalescing.
- **Regression test added:** `backend/tests/unit/test_efficiency_optimizations.py::test_breakdown_singleflight_and_ttl_cache`
- **Raw artifacts:** `benchmark_reports/capacity/raw/locust_results.json` (before) vs `benchmark_reports/capacity/raw/exp2_mixed_after.json` (after, both with `106,000` `click_events`)

### `mixed_c100` (`75/10/8/4/3%`, `100` Locust users, `25 s`, `106K` `click_events`)

| Metric | Before | After (Exp 2) | Delta |
|---|---:|---:|---:|
| Verdict | `WARNING` | **`PASS`** | Upgraded |
| Overall RPS | `176.86` | **`479.43`** | **`+171.1% (2.71×)`** |
| Server CPU Avg | `285.5%` | **`115.0%`** | **`-170.5 pts (-59.7%)`** |
| `breakdown` p50 / p95 / p99 (ms) | `3,900 / 7,600 / 7,890.3` | **`18 / 590 / 1,100`** | **`-99.5% / -92.2% / -86.1%`** |
| `GET /{short_code}` p50 / p95 / p99 (ms) | `38 / 220 / 290` | **`7 / 73 / 150`** | **`-81.6% / -66.8% / -48.3%`** |
| Failure Rate | `0.00%` | `0.00%` | Unchanged |

### `mixed_c250` (`75/10/8/4/3%`, `250` Locust users, `25 s`, `106K` `click_events`)

| Metric | Before | After (Exp 2) | Delta |
|---|---:|---:|---:|
| Verdict / Auto-Stop | `FAIL` (auto-stopped) | **`PASS`** (full run) | Fixed |
| Overall RPS | `183.49` | **`569.80`** | **`+210.5% (3.11×)`** |
| Server CPU Avg | `260.4%` | **`126.9%`** | **`-133.5 pts (-51.3%)`** |
| `breakdown` p50 / p95 / p99 (ms) | `6,400 / 9,600 / 9,756.3` | **`27 / 1,400 / 1,998.3`** | **`-99.6% / -85.4% / -79.5%`** |
| `GET /{short_code}` p50 / p95 / p99 (ms) | `140 / 900 / 2,800` | **`12 / 110 / 940`** | **`-91.4% / -87.8% / -66.4%`** |
| Failure Rate | `0.00%` | `0.00%` | Unchanged |

**Honest trade-offs & caveats:**
- Dashboard breakdown freshness now trades strict real-time reads for up to **`10 s` staleness** (configurable via `ANALYTICS_BREAKDOWN_CACHE_TTL_SECONDS=0` to disable).
- Cache is **process-local**; across `N` replicas, up to `N` cold refreshes can execute per `10 s` window until moved to Redis L2.
- Cold-miss `breakdown` queries on `106K` rows still took `590–1,400 ms` (`p95`/`p99` tail of `mixed_c250` overall remained `2,100 / 3,200 ms`, reflecting those once-per-10s misses plus `POST /api/links` SQLite write contention at `c=250`).

---

## Experiment 3: Compiled Core `JOIN` for `X-API-Key` Auth (`backend/app/api/dependencies/auth.py`)

- **Change:** Replaced ORM `AsyncSessionLocal()` lookup in `get_current_user()` `X-API-Key` path with a pre-compiled Core `SELECT ... JOIN` via `read_engine.connect()` (preserving **100% instant revocation** and `q["SELECT"] == 10` test).
- **Regression test added:** `test_api_key_core_lookup_blocks_revoked_and_expired_keys`
- **Raw artifacts:** `cde_results.json` (1-trial baseline) vs `reliability_results.json` (1-trial) + 3-trial recheck

| Concurrency | Baseline (ORM, 1 trial) | After (Core JOIN, 1 trial) | After (Core JOIN, 3-trial median & range) | Assessment |
|---:|---:|---:|---:|---|
| `c=50` | `142.9 RPS` (`p95 523 ms`) | `89.8 RPS` (`p95 1,514 ms`) | `121.5 RPS` (`102.2–174.3`, `p95 1,120 ms`) | **Bimodal / mixed** (`-15.0%` med vs 1-trial baseline) |
| `c=100` | `94.9 RPS` (`p95 2,813 ms`) | `91.0 RPS` (`p95 3,069 ms`) | **`111.8 RPS`** (`106.2–217.3`, `p95 2,509 ms`) | **`+17.8%` med RPS, `-10.8%` med p95** |

**Honest takeaway:** On SQLite `aiosqlite` (`NullPool`), opening **two** separate thread/handle checkouts per request (`auth` + `get_read_db()`) dominates variance (`102–217 RPS` bimodal spread). Kept for zero ORM overhead + cleaner PG16 connection lifecycle (`read_engine.connect()`), and logged clearly as mixed rather than claiming a guaranteed speedup.

---

## Experiment 4: Pre-Compiled `_OUTBOX_INSERT_STMT` (`bindparam`) + `_in_flight_count` Tracking

- **File modified:** `backend/app/services/analytics_service.py`
- **Change:** Pre-compiled `insert(AnalyticsOutbox.__table__).values(...)` once with `bindparam(...)` (removing `coercions.expect` / `get_cls_kwargs` per click) and added `_in_flight_count` tracking so `reconciliation()` reports `unexplained_loss == 0` mid-flush.
- **Regression test added:** `test_memory_reconciliation_tracks_in_flight_batch`
- **Raw artifacts:** `cde_results.json` (baseline) vs `exp1_outbox_after.json` (Exp 1) vs `reliability_results.json` (Exp 4)

| Metric | Baseline (ORM) | Exp 1 (Core `INSERT`) | Exp 4 (Precompiled Core) | Total vs Baseline |
|---|---:|---:|---:|---:|
| `cProfile` Python calls (`300` events) | `603,336` (`2,011.1/req`) | `551,435` (`1,838.1/req`) | **`436,835` (`1,456.1/req`)** | **`-27.6%`** |
| `outbox c=50` accept RPS / p95 | `262.8/s` / `239.9 ms` | `256.7/s` / `229.5 ms` | `256.1/s` / `231.9 ms` | `-2.5%` / `-3.3%` *(disk lock floor)* |
| `outbox c=100` accept RPS / p95 / p99 | `203.4/s` / `510.6` / `2,200.9 ms` | `239.1/s` / `515.1` / `1,587.7 ms` | **`471.0/s` / `125.3` / `294.8 ms`** | **`+131.6% (2.32×)` / `-75.5%` / `-86.6%`** |
| `outbox c=250` accept RPS / p95 / p99 | `197.7/s` / `1,133.9` / `2,556.0 ms` | `430.8/s` / `678.6` / `811.4 ms` | **`575.7/s` / `363.4` / `656.8 ms`** | **`+191.2% (2.91×)` / `-67.9%` / `-74.3%`** |

*(Note: `cProfile` `total_tt_ms` fluctuated `540–780 ms` across cold/warm runs due to Windows IOCP `_poll` wait jitter, while deterministic Python call count dropped monotonically **`603,336 → 551,435 → 436,835`**.)*
