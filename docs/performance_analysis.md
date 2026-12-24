# Performance Analysis

## 1. Bottlenecks Fixed

1. **DB-miss path overhead (`app/db/session.py`, `app/cache/link_cache.py`):** Replaced ORM `AsyncSession` + `URLRepository` instantiation on every cache miss with pre-compiled Core `fetch_redirect_target_core()`, pre-bound L2 Prometheus handles, and `memory://` JSON bypass (real Redis still stores JSON). Improved **same-window** Cold Zipf 10K (`+37.4%`) and Uniform Random 100K (`+29.0%`).
2. **Analytics flush saturation (`app/services/analytics_service.py`):** Eliminated per-flush `SELECT id FROM links WHERE id IN (...)` (falls back only on FK `IntegrityError`), enabled adaptive batch sizing up to `2,000`, switched to Core `Table` `insert()`, and added hourly `click_rollups` upsert. Raised live soak drain `2.5×` (`~1,720 → ~4,334 events/s`) and achieved **`15,836/s` (`streams`) / `12,825/s` (`outbox`)** in 100K standalone reconciliation with **`0` unexplained loss**.
3. **Link creation & dashboard read overhead:** Switched `insert_link` to `INSERT ... RETURNING` (removes post-insert `refresh()` `SELECT`) and switched `get_overview_analytics()` to query pre-aggregated hourly `click_rollups`.
4. **Silent queue drops:** Replaced silent `QueueFull` drops with explicit `delivery_policy="durable"` accounting (`rejected_total`), durable `analytics_outbox` fallback on Stream outage, retries with exponential backoff, and `analytics_dead_letters` DLQ.

## 2. Remaining Bottlenecks & Environmental Limits

- **Windows ARM64 laptop clock variance (~3× swing):** Observed `3,008 RPS` (low-clock) vs `9,156 RPS` (high-clock) on the exact same single-worker binary. Production-representative comparisons belong on pinned Linux hosts/containers.
- **SQLite single-writer ceiling:** Raw per-click `click_events` inserts + `event_id` uniqueness + `click_rollups` upsert cap live SQLite drain around `~4.3K events/s` under concurrent redirects. Real PostgreSQL 16 + dedicated `analytics-worker` replicas remove single-writer lock contention.
- **Uniform-random working set vs. memory:** At `L1=10K` across `100K` uniform keys, hit rate is capped around `~10%` steady state (observed `2.42%` in short 6s windows). Production deployments should size `L1_CACHE_MAX_SIZE` + `redis-cache` memory to the active daily working set.
- **Missing local daemons:** PostgreSQL 16, Redis 7, PgBouncer, Nginx, and Docker Compose are configured and ready in `docker-compose.yml` + `.github/workflows/ci.yml`, but unexecuted on this workstation.

See full tables and charts in [benchmark_reports/comparison.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/comparison.md).
