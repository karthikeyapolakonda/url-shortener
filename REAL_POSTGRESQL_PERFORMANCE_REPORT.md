# Real PostgreSQL 16 Performance Report

**Date:** `2026-12-25` | **Status:** **`BLOCKED`** (no Docker, WSL2, or native PostgreSQL 16 / PgBouncer on Windows 11 Home ARM64 host).  
**Honesty Notice:** **Zero** PostgreSQL 16 TPS, latency, `EXPLAIN ANALYZE`, or PgBouncer `SHOW POOLS;` measurements exist yet. Historical SQLite 3 WAL numbers below are listed **strictly for reference** and are **never** represented as PostgreSQL results.

---

## 1. Configured Stack Ready for Execution (`docker-compose.yml`)

| Layer | Configuration | Verified Offline | Live Runtime |
|---|---|---|---|
| PostgreSQL | `postgres:16-alpine` (native `linux/arm64`), `scram-sha-256`, `max_connections=200`, `shared_buffers=256MB`, `effective_cache_size=768MB`, `statement_timeout=15000` | YAML OK | **BLOCKED** |
| PgBouncer | `edoburu/pgbouncer:1.22.1-p0` (native `linux/arm64`), `POOL_MODE=transaction`, `MAX_CLIENT_CONN=500`, `DEFAULT_POOL_SIZE=60`, `RESERVE_POOL_SIZE=10` | Budget `70 << 200` | **BLOCKED** |
| SQLAlchemy `asyncpg` | `DB_USE_PGBOUNCER=true`, `DB_USE_NULL_POOL=true`, `statement_cache_size=0`, `prepared_statement_cache_size=0`, randomized `prepared_statement_name_func` ([session.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/db/session.py)) | Unit tests PASS | **BLOCKED** |
| Migrations | Dedicated one-shot `migrate` service (`alembic upgrade head`) before API/worker startup | YAML OK | **BLOCKED** |
| Strict mode | `STRICT_INFRA_MODE=true` rejects `sqlite*` URLs at startup | Unit test PASS | **BLOCKED** |

---

## 2. Historical Non-PostgreSQL Baseline (SQLite 3 WAL — Reference Only)

| Query / Operation | Verified SQLite WAL Baseline | Expected PostgreSQL 16 Test |
|---|---|---|
| Redirect cold distinct (`c=100 / 250 / 500`) | `1,676.8 / 1,023.9 / 849.2 RPS` | `NOT RUN` (`BLOCKED`) |
| Single link create (`c=10`) | `162.9 links/s` (`3.0` q/link, `0` dupes) | `NOT RUN` (`BLOCKED`) |
| Bulk-100 link create (`c=1`) | `3,474.2 links/s` (`0.03` q/link, `0` dupes) | `NOT RUN` (`BLOCKED`) |
| Durable outbox accept (`c=50 / 100 / 250`, Exp 4) | `256.1 / 471.0 / 575.7/s` (`p95=363.4 ms` @ `c=250`) | `NOT RUN` (`BLOCKED`) |
| `EXPLAIN` redirect lookup | `SEARCH links USING INDEX ix_links_short_code` | Step 7b captures `EXPLAIN (ANALYZE, BUFFERS)` |
| `EXPLAIN` outbox claim | `SEARCH analytics_outbox USING INDEX ix_analytics_outbox_status_retry` | Step 7b captures `FOR UPDATE SKIP LOCKED` plan |

---

## 3. Capture Plan Once Docker/WSL2 Runs

[run_real_infra_validation.sh](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/run_real_infra_validation.sh) automatically writes:
- `raw/pg_version.txt` (`SELECT version()`)
- `raw/alembic_verify.txt` (`current` → `downgrade -1` → `upgrade head`)
- `raw/pg_explain_analyze.txt` (`EXPLAIN (ANALYZE, BUFFERS)` on 100K seeded rows for redirect lookup, keyset pagination, and `FOR UPDATE SKIP LOCKED`)
- `raw/infra_*.txt` (`pg_stat_activity` + PgBouncer `SHOW POOLS;` / `SHOW STATS;`)
- `benchmark_reports/postgres_redis/real_infra_validation.json`
