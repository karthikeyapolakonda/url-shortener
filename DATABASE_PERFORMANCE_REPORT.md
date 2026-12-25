# Database Performance Report — Stub URL Shortener (`v3.0.0`)

> **Database Distinction:** Local runtime measurements and `EXPLAIN QUERY PLAN` outputs below were captured on **SQLite 3 (WAL mode, temp disk DB, `20,000` seeded links / up to `446,048` click events)** — **NOT** PostgreSQL 16. All PostgreSQL 16 live execution metrics (`pg_stat_activity`, `EXPLAIN (ANALYZE, BUFFERS)`, WAL fsync latency, `FOR UPDATE SKIP LOCKED` contention) are explicitly marked **`BLOCKED`**.

---

## 1. Schema, Constraints & Indexing Architecture (`backend/app/models/url.py`)

| Table | Key Indexes / Unique Constraints | Primary Workload |
|---|---|---|
| `users` | `email` (UNIQUE), `id` (PK) | Auth / user lookup |
| `links` | `short_code` (UNIQUE), `(owner_id, created_at)`, `(owner_id, clicks)`, `(owner_id, is_active)`, `(is_active, expires_at)`, `UNIQUE(owner_id, idempotency_key)` | Redirect miss, pagination, popular links, expiration sweep, idempotent create |
| `click_events` | `event_id` (UNIQUE), `(link_id, occurred_at)`, `(occurred_at)`, `(link_id, device_type)`, `short_code` | Idempotent raw analytics & breakdown scans |
| `click_rollups` | `UNIQUE(link_id, bucket_hour)`, `(bucket_hour)` | O(hours) dashboard overview & timeseries |
| `analytics_outbox` | `event_id` (UNIQUE), `(status, next_retry_at)`, `(created_at)` | Crash-safe transactional outbox |
| `analytics_dead_letters` | `event_id` (UNIQUE), `(failed_at)` | Retry-exhausted / malformed event quarantine |
| `api_keys` | `key_hash` (UNIQUE), `(user_id)` | Scoped `X-API-Key` JOIN auth |
| `refresh_tokens` | `jti` (UNIQUE), `(user_id)` | Atomic rotation & replay family revocation |

---

## 2. Actual SQLite `EXPLAIN QUERY PLAN` Results (`benchmark_reports/reliability/reliability_results.json`)

| Query | Actual Plan | Assessment |
|---|---|---|
| `redirect_lookup_by_short_code` | `SEARCH links USING INDEX ix_links_short_code (short_code=?)` | **PASS** — O(log N) unique lookup, zero table scan |
| `list_links_offset` | `SEARCH links USING INDEX ix_links_owner_created_at (owner_id=?)` | **PASS** — uses composite owner/time index |
| `list_links_keyset` | `SEARCH links USING INDEX ix_links_owner_created_at (owner_id=? AND created_at<?)` | **PASS** — O(log N) deep cursor pagination |
| `popular_links` | `SEARCH links USING INDEX ix_links_owner_clicks (owner_id=?)` | **PASS** — avoids full sort scan |
| `overview_agg` | `SEARCH links USING COVERING INDEX ix_links_owner_clicks (owner_id=?)` | **PASS** — covering index scan |
| `timeseries_rollup` | `SEARCH l USING COVERING INDEX ix_links_owner_active` → `SEARCH cr USING UNIQUE (link_id=?)` + `USE TEMP B-TREE FOR GROUP BY` | **PASS** — reads hourly rollups, not raw clicks |
| `breakdown_dim_scan` | `SEARCH l USING COVERING INDEX ix_links_owner_active` → `SEARCH ce USING ix_click_events_link_occurred_at` + `TEMP B-TREE` | **BOTTLENECK** — 6 scans × `106K` rows = **`742.5 ms`** standalone; mitigated by Exp 2 `10 s` LRU+TTL singleflight cache |
| `outbox_claim_pending` | `SEARCH analytics_outbox USING INDEX ix_analytics_outbox_status_retry (status=? AND next_retry_at<?)` + `USE TEMP B-TREE FOR ORDER BY` | **WARNING (minor)** — adding `id` as 3rd index column would eliminate `ORDER BY id` sort at large backlog |
| `api_key_join_lookup` | `SEARCH ak USING sqlite_autoindex_api_keys_1 (key_hash=?)` → `SEARCH u USING INTEGER PRIMARY KEY (rowid=?)` | **PASS** — O(log N) single JOIN |
| `expiration_sweep` | `SEARCH links USING INDEX ix_links_is_active_expires_at (is_active=? AND expires_at>? AND expires_at<?)` | **PASS** — bounded batch `LIMIT 500` |

---

## 3. Query & Write Performance Measurements (SQLite WAL)

| Operation | Conns | Throughput | p50 (ms) | p95 (ms) | p99 (ms) | Queries / Op | Notes |
|---|---:|---:|---:|---:|---:|---:|---|
| Single `POST /api/links` | 10 | **162.9 links/s** | 14.07 | 152.69 | 773.25 | `3.00` | `0` duplicates |
| Single `POST /api/links` | 50 / 100 | 124.3 / 134.7 links/s | 218.4 / 420.0 | 729.8 / 1,105.7 | 1,230 / 1,282 | `3.00` | SQLite single-writer serialization |
| Bulk-100 `POST /api/links/bulk` | 1 | **3,474.2 links/s** | 28.52 | 30.11 | 30.11 | **`0.03`** | **100× fewer queries/link** vs single |
| Bulk-100 `POST /api/links/bulk` | 5 / 10 | 3,089.5 / 2,166.8 links/s | 134.4 / 294.3 | 160.2 / 453.8 | 160.2 / 453.8 | `0.03` | `0` duplicates |
| Cold distinct redirect SELECTs | 100 / 500 | 1,676.8 / 849.2 RPS | 3.45 / 325.3 | 201.3 / 513.1 | 242.9 / 557.7 | `~1.0` | Core `fetch_redirect_target_core()` |
| Durable `outbox` Baseline (ORM) | 50 / 100 / 250 | 262.8 / 203.4 / 197.7/s | 107.3 / 334.6 / 963.0 | 239.9 / 510.6 / 1,133.9 | 1,520 / 2,201 / 2,556 | `~1.15` | `2,011.1` Python calls/req |
| Durable `outbox` Exp 1 (Core) | 50 / 100 / 250 | 256.7 / 239.1 / 430.8/s | 95.4 / 283.7 / 300.5 | 229.5 / 515.1 / 678.6 | 1,066 / 1,588 / 811 | `~1.15` | `-40.2%` CPU (`903→540 ms`/300) |
| Durable `outbox` Exp 4 (Precompiled) | 50 / 100 / 250 | 256.1 / **471.0** / **575.7/s** | 102.8 / **77.8** / **232.3** | 231.9 / **125.3** / **363.4** | 1,639 / **294.8** / **656.8** | `~1.15` | **`1,456.1` calls/req**, **`2.91×` at `c=250`** |
| `X-API-Key` `GET /api/links` (Core JOIN) | 50 / 100 (3 trials) | med `121.5` / `111.8` RPS | — | med `1,120` / `2,509` | — | `2.0` | Bimodal `aiosqlite` `NullPool` (`102–217 RPS`) |

---

## 4. PostgreSQL 16 & PgBouncer Pool Configuration Analysis

- **Compose topology (`docker-compose.yml`):** `api` (`2` replicas × `4` Uvicorn workers = `8` workers) + `analytics-worker-1/2` + `cleanup-worker` → **PgBouncer `1.22.1-p0` (transaction mode)** → **PostgreSQL `16-alpine` (`max_connections=200`)**.
- **Pool math:** `default_pool_size (60) + reserve_pool_size (10) = 70 << 197` usable connections (`max_connections=200 - 3` superuser reserved). App sets `DB_USE_NULL_POOL=true` so SQLAlchemy does **not** double-pool on top of PgBouncer.
- **Prepared-statement safety (`backend/app/db/session.py:21-36`):** When `DB_USE_PGBOUNCER=true`, disables both `statement_cache_size=0` and `prepared_statement_cache_size=0` with randomized `prepared_statement_name_func` (`__asyncpg_{uuid4()}__`) to prevent `DuplicatePreparedStatementError` across pooled backend connection reuse.
- **One-shot migrations:** Dedicated `migrate` service runs `alembic upgrade head` directly against `postgres:5432` (`DB_USE_PGBOUNCER=false`) before `api` and workers start (`condition: service_completed_successfully`).
- **Batch persistence:** `persist_events_idempotently()` uses positional `$1..$N` multi-row `INSERT INTO click_events ... ON CONFLICT (event_id) DO NOTHING RETURNING event_id` (`500` rows/chunk) plus atomic `ON CONFLICT DO UPDATE` on `click_rollups` and batched `UPDATE links SET clicks = clicks + :delta`.
- **Minor architectural observation:** `redirect.py:69` (`Depends(get_url_service)`) allocates a DB session on non-fast-path redirects even on cache hits; `FastRedirectASGIMiddleware` avoids this for all normal unprotected redirects.

---

## 5. Blocked PostgreSQL 16 Validations

| Test | Status | Blocker |
|---|---|---|
| Live `EXPLAIN (ANALYZE, BUFFERS)` on 100K+ PG16 rows | `BLOCKED` | No `docker`, `wsl`, or `postgres` locally |
| PgBouncer transaction-pooling load test (`6432`) | `BLOCKED` | No `docker` / `pgbouncer` locally |
| Multi-worker `FOR UPDATE SKIP LOCKED` under real load | `BLOCKED` | Wired in `.github/workflows/ci.yml` (`postgres-redis-integration`) |
| PG16 connection-pool exhaustion & `statement_timeout` test | `BLOCKED` | Requires live PG16 |
| Real PG16 write throughput (`outbox` / bulk create) | `BLOCKED` | Requires live PG16 |
