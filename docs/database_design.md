# Database Design & Connection Pooling

## Schema Evolution (Safe, Additive Alembic Migrations)

- `20260629_0001`: Initial `users`, `links`, `click_events` tables.
- `20261221_0002`: Expiration & time-series indexes.
- `20261221_0003`: Composite `(is_active, expires_at)` and `(owner_id, clicks)` indexes.
- `20261221_0004`: Strictly additive upgrade adding `click_rollups`, `analytics_outbox`, `analytics_dead_letters`, `refresh_tokens`, `password_reset_tokens`, `email_verification_tokens`, `api_keys`, `custom_domains`, `abuse_reports`, `blocked_domains`, `audit_logs`, plus privacy (`ip_hash`), idempotency (`event_id`, `idempotency_key`), metadata, password hash, optimistic-lock `version`, and RBAC columns. Verified round-trip `upgrade -> downgrade -1 -> upgrade`.

## PostgreSQL Connection Budget (Fixing the Audit's 400/400 Bug)

The earlier Compose config allowed `2 replicas × 4 workers × (20 + 30) = 400` connections directly into PostgreSQL `max_connections=400`, leaving **zero headroom** (Postgres reserves 3 superuser slots by default).

**Fixed budget via PgBouncer transaction pooling (`pgbouncer/pgbouncer.ini`):**
- `api`: `2 replicas × 4 workers × (DB_POOL_SIZE=10 + DB_MAX_OVERFLOW=10) = 160` max client connections → PgBouncer.
- `analytics-worker` + `cleanup-worker`: `~30` client connections → PgBouncer.
- PgBouncer: `max_client_conn = 500`, **`default_pool_size = 60`**, `reserve_pool_size = 10` → **≤ 70 actual PostgreSQL backend connections** against `max_connections = 200` (**65% headroom** for migrations, admin sessions, and read replicas!).

## Key Query Optimizations

- **`fetch_redirect_target_core()`:** Compiled SQLAlchemy Core `SELECT` directly on `read_engine.connect()`, skipping `AsyncSession` and `URLRepository` instantiation on every cache miss.
- **`INSERT ... RETURNING`:** Eliminates the extra post-insert `refresh()` `SELECT` round-trip in `POST /api/links`.
- **`click_rollups` (hourly pre-aggregation):** `GET /api/analytics/summary` and `/timeseries` scan hourly rollup buckets (`O(hours)`) instead of raw `click_events`.
- **Keyset pagination:** `(created_at, id)` cursor pagination avoids deep `OFFSET` scans.
- **Deadlock-safe `executemany` `UPDATE`:** Link click increments are sorted ascending by `id` inside a single Core `Table` `UPDATE`.
- **SQLite WAL tuning (local dev/tests):** `cache_size = -128000` (128 MB page cache), `mmap_size = 268435456`, `busy_timeout = 15000 ms`, `synchronous = NORMAL`.
