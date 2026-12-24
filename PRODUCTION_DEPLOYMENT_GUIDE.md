# Production Deployment Guide

This guide covers the **two supported deployment architectures**:
1. **Docker Compose Production Stack** (PostgreSQL 16 + PgBouncer + dual Redis 7 + Nginx + dedicated workers + Prometheus/Grafana — recommended for high concurrency / load testing).
2. **Low-Cost Cloud Demo Stack** (Vercel frontend + Render backend + Neon Postgres + Upstash Redis TLS — currently live, low-throughput/free-tier constrained).

---

## 1. Architecture & Connection Pool Budget (Docker Compose)

```mermaid
flowchart LR
    C[Clients] --> N[Nginx :8000]
    N --> A1[api replica 1 x4 workers]
    N --> A2[api replica 2 x4 workers]
    A1 & A2 --> RC[redis-cache :6379<br/>allkeys-lru, no disk]
    A1 & A2 --> RS[redis-streams :6380<br/>noeviction, AOF everysec]
    A1 & A2 --> PB[PgBouncer :5432<br/>transaction mode]
    W1[analytics-worker-1] --> RS
    W2[analytics-worker-2] --> RS
    W1 & W2 --> PB
    CW[cleanup-worker] --> RC
    CW --> PB
    M[migrate one-shot] --> PG[(PostgreSQL 16<br/>max_connections=200)]
    PB --> PG
    PR[Prometheus :9090] --> A1 & A2
    PR --> EXP[PG + Redis Exporters]
    G[Grafana :3001] --> PR
```

### Verified Pool Math (`docker-compose.yml`)
- **PostgreSQL `max_connections`:** `200` (reserve ~10–15 for superuser/monitoring/migrations).
- **Application SQLAlchemy pool mode:** `DB_USE_PGBOUNCER=true`, `DB_USE_NULL_POOL=true` (no client-side QueuePool double-pooling; `statement_cache_size=0`, `prepared_statement_cache_size=0`, randomized `prepared_statement_name_func` to prevent `DuplicatePreparedStatementError`).
- **PgBouncer budget:** `DEFAULT_POOL_SIZE=60` + `RESERVE_POOL_SIZE=10` = **`70` max backend PG connections** (`70 << 190` safe headroom), `MAX_CLIENT_CONN=500`.
- **Internal port mapping:** `edoburu/pgbouncer:1.22.1-p0` (multi-arch `amd64`/`arm64`) listens on internal port `5432`, published on host `6432:5432`.

---

## 2. Secrets & Required Environment Variables

Generate independent secrets (never commit `.env`):
```bash
python -c "import secrets; print('JWT_SECRET_KEY=' + secrets.token_urlsafe(48))"
python -c "import secrets; print('ANALYTICS_IP_HASH_SALT=' + secrets.token_urlsafe(32))"
python -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(24))"
python -c "import secrets; print('GRAFANA_ADMIN_PASSWORD=' + secrets.token_urlsafe(18))"
```

Production invariants enforced at startup (`backend/app/core/config.py`):
- `JWT_SECRET_KEY` ≥ 32 chars and not the default placeholder.
- `ANALYTICS_IP_HASH_SALT` customized.
- `EXPOSE_DEV_TOKENS=false`.
- `REDIS_PUBSUB_SOCKET_TIMEOUT_SECONDS` > `REDIS_PUBSUB_POLL_TIMEOUT_SECONDS`.
- Set `TRUST_PROXY_HEADERS=true` and **`TRUSTED_PROXY_HOPS=1`** (set `2` if adding a CDN like Cloudflare in front of Nginx!).

---

## 3. Startup, Migrations & Verification (Linux / Docker Host or Oracle Always Free ARM64 VM)

```bash
# 1. Start stack (migrate runs once directly against postgres:5432 BEFORE api/workers start)
docker compose up -d --build

# 2. Verify one-shot migration exited 0 and all services are healthy
docker compose ps
docker compose logs migrate

# 3. Validate health & readiness through Nginx
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/health/ready
# Expected: database=ok, redis_cache=ok, redis_streams=ok, analytics=ok

# 4. Run real-infrastructure validation (NOT yet executed on local Windows host)
DATABASE_URL=postgresql+asyncpg://postgres:<PW>@127.0.0.1:6432/url_shortener \
  REDIS_CACHE_URL=redis://127.0.0.1:6379/0 \
  REDIS_STREAMS_URL=redis://127.0.0.1:6380/0 \
  python benchmark_reports/postgres_redis/validate_real_infra.py
```

**Controlled single-IP benchmark profile ONLY (never in production):**
```bash
NGINX_CONFIG=./nginx/nginx.benchmark.conf docker compose up -d nginx
```

---

## 4. Monitoring & Alerting

- **Prometheus (`:9090`):** scrapes `api` replicas directly via Docker DNS (`dns_sd_configs: [api]`, not Nginx) + `postgres-exporter:9187`, `redis-cache-exporter:9121`, `redis-streams-exporter:9121`.
- **Grafana (`:3001`):** auto-provisioned datasource (`Prometheus`) and 5 dashboards (`api_performance.json`, `postgresql.json`, `redis.json`, `analytics_pipeline.json`, `url_shortener.json`). No high-cardinality labels (`user_id`, `short_code`, `ip_address`, `original_url`).
- **Key SLO signals:** `http_request_duration_seconds`, `cache_requests_total{layer,result}`, `cache_singleflight_coalesced_total`, `analytics_queue_depth`, `analytics_dlq_depth`, `redis_instance_up{role}`, `redis_instance_circuit_breaker_state{role}`, `rate_limit_decisions_total{bucket,outcome}`.

---

## 5. Backup, Restore & Rollback

### PostgreSQL Backup & Restore
```bash
# Backup (custom compressed format)
docker compose exec -T postgres pg_dump -U postgres -Fc url_shortener > backup_$(date +%Y%m%d_%H%M).dump

# Restore to a clean database
cat backup_YYYYMMDD_HHMM.dump | docker compose exec -T postgres pg_restore -U postgres -d url_shortener --clean --if-exists
```

### Redis Streams (`redis-streams`)
- Volume `redis_streams_data` stores `appendonly.aof` (`--appendfsync everysec`).
- Note: `everysec` accepts up to **≤1 s** of data loss on sudden OS power cut; if zero-loss is required on hard power loss, switch to `appendfsync always` (at lower write throughput) or run `ANALYTICS_BACKEND=outbox` directly on PostgreSQL.

### Rollback Procedure
1. **App rollback:** redeploy previous container image tag / Git commit (`git checkout <sha> && docker compose up -d --build api analytics-worker-1 analytics-worker-2 cleanup-worker`).
2. **Migration rollback:** only revert additive migrations after taking a `pg_dump` backup (`docker compose run --rm migrate alembic downgrade -1`).
3. **Cache flush on emergency:** `docker compose exec redis-cache redis-cli FLUSHDB` (safe — PostgreSQL is the source of truth; **never** flush `redis-streams`!).

---

## 6. Horizontal Scaling Guide

- **API tier:** scale `api` replicas (`docker compose up -d --scale api=4`) and keep `DB_USE_NULL_POOL=true` behind PgBouncer. Adjust `MAX_CLIENT_CONN` if total concurrent app transactions grow; keep `DEFAULT_POOL_SIZE + RESERVE_POOL_SIZE < postgres.max_connections - 15`.
- **Analytics tier:** add explicit uniquely-named worker services (`analytics-worker-3`, etc. — never use `deploy.replicas` with shared `ANALYTICS_CONSUMER_NAME`, or `XAUTOCLAIM` ownership collides).
- **Read-heavy DB scale:** add a PostgreSQL streaming replica and set `READ_DATABASE_URL` (redirect misses & read endpoints route automatically to `read_engine`).

---

## 7. Cloud Demo Stack (Render Free + Neon + Upstash)

- **Live URLs:** Frontend `https://url-shortener-nexlink.vercel.app` · Backend `https://url-shortener-backend-lrz2.onrender.com`
- **Recommended Render settings:**
  - Health Check Path & UptimeRobot URL: **`/health/live`** (0 DB queries, 0 Redis commands).
  - `REDIS_ENABLED=true`, `REDIS_CACHE_URL=rediss://default:<TOKEN>@<HOST>.upstash.io:6379` (no quotes; double `s` TLS).
  - `REDIS_MAX_CONNECTIONS=25`, `REDIS_CONNECT_TIMEOUT_SECONDS=3.0`, `REDIS_SOCKET_TIMEOUT_SECONDS=2.0`.
  - `CACHE_PUBSUB_ENABLED=false`, `ANALYTICS_BACKEND=outbox`, `ANALYTICS_DELIVERY_POLICY=durable` (avoids burning Upstash Free's `500K cmds/mo` cap with idle polling).
  - `ANALYTICS_OUTBOX_IDLE_MAX_MS=60000`, `EXPIRATION_CLEANUP_INTERVAL_SECONDS=300`, `DB_SLOW_QUERY_MS=250` (if cross-region with Neon).
  - If Neon URL uses `-pooler`, set `DB_USE_PGBOUNCER=true` and `DB_USE_NULL_POOL=true`.
- **Expected limits:** Render Free is `0.1 CPU / 512 MB RAM`; Upstash Free is `250 MB / 500K cmds/mo`. Use the Docker stack on a VPS (e.g., Oracle Cloud Always Free `VM.Standard.A1.Flex` — up to `2 OCPU / 12 GB RAM` as of June 2026) for high-concurrency load tests.
