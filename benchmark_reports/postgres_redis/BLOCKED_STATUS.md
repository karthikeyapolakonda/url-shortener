# Suite B Status: Real PostgreSQL 16 + Redis 7 (BLOCKED Locally)

**Status:** **NOT EXECUTED / BLOCKED** on this workstation (Windows 11 ARM64).

## Missing Runtime Dependencies

Verified absent on `PATH` and standard install paths:
- `docker` / `docker-compose` / `podman`
- `wsl` (WSL2 not installed)
- `postgres` / `psql`
- `redis-server` / `redis-cli` / `memurai`
- `nginx` / `k6`

Per audit & engineering integrity rules, **no SQLite WAL or `InMemoryRedis` measurement is presented as PostgreSQL or Redis performance.**

## What IS Implemented and Ready for Execution

- **Production Compose stack:** [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml) (PostgreSQL 16 `max_connections=200`, PgBouncer `transaction` pool `default_pool_size=60`, isolated `redis-cache` `allkeys-lru` + `redis-streams` `noeviction` AOF `everysec`, `api` × 2 replicas × 4 workers, `analytics-worker` × 2, `cleanup-worker`, Nginx, Prometheus, Grafana).
- **CI workflow with real Postgres 16 + Redis 7 service containers:** [.github/workflows/ci.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/.github/workflows/ci.yml).
- **Migrations:** `alembic upgrade head` (`0001 -> 0004`) verified on SQLite; PostgreSQL dialect branches (`on_conflict_do_update`, `fk_links_domain_id`, `true`/`false` defaults) authored for PostgreSQL 16.

## Commands Once Docker Desktop Is Installed

```bash
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export JWT_SECRET_KEY="$(openssl rand -hex 32)"
export ANALYTICS_IP_HASH_SALT="$(openssl rand -hex 24)"
docker compose up --build -d
curl -sf http://localhost:8000/health/ready | python3 -m json.tool
# Verify redis.mode == "redis" and analytics.backend == "streams"
curl -sf http://localhost:8000/api/ops/stats | python3 -m json.tool
```
