# Real PostgreSQL 16 Benchmark Report (`GitHub Actions`)

**Status:** **`NOT RUN`** (awaiting approval to push a non-`main` branch / trigger `.github/workflows/integration-postgres-redis.yml`)  
**Target Runner Architecture:** GitHub-hosted `ubuntu-latest` (`x86_64` — exact value captured in `raw/runner_hardware.txt`).  
**Honesty Notice:** Zero real PostgreSQL 16 throughput, latency, or `EXPLAIN (ANALYZE, BUFFERS)` values exist yet. Historical SQLite WAL figures (`1,676.8 RPS` cold `c=100`, `3,474.2 links/s` bulk-100, `575.7/s` outbox Exp 4) are **not** PostgreSQL 16 results.

## Artifact Fields Auto-Captured Once Workflow Runs
- `raw/pg_version.txt` (`SELECT version()`)
- `raw/alembic_verify.txt` (`upgrade head` → `downgrade -1` → `upgrade head`)
- `raw/pg_explain_analyze.txt` (`EXPLAIN (ANALYZE, BUFFERS)` on 100K seeded rows: redirect lookup, keyset pagination, `FOR UPDATE SKIP LOCKED`)
- `raw/infra_*.txt` (`pg_stat_activity` by state + PgBouncer `SHOW POOLS;` / `SHOW STATS;`)
- `postgres_redis/real_infra_validation.json`
