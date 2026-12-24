# Real-Infrastructure Preflight Fix Report

**Status:** All 7 static preflight issues fixed and verified offline with unit, integration, Alembic, Ruff, YAML/JSON, and Compose dependency checks. **Live Docker, PostgreSQL 16, Redis 7, PgBouncer, Nginx, and failover validation remain BLOCKED / NOT EXECUTED** because Docker Engine / Docker Desktop and WSL2 are not installed on this machine.

Preserved evidence directories (untouched):
- `benchmark_audit/` — 132 files
- `benchmark_reports/` — 41 files
- `backend/benchmarks/` — 56 files

---

## 1. Environment & Installed Dependency Versions

| Item | Verified Value |
|---|---|
| OS / Host | Windows 11 Home Single Language, Build `26300` |
| CPU / Architecture | `Snapdragon(R) X - X126100 - Qualcomm(R) Oryon(TM) CPU` (`Architecture: 12` / ARM64, 8 cores / 8 logical processors) |
| RAM | `15.61 GB` total |
| Python (`.venv`) | `3.12.10` |
| Key Packages | `sqlalchemy==2.1.10`, `asyncpg==0.32.0`, `redis==8.2.1`, `pyyaml==6.0.5`, `prometheus-client==0.27.0`, `alembic==1.20.1`, `fastapi==0.168.3`, `pydantic==2.14.4` |
| Available CLI | `winget` (`C:\Users\karth\AppData\Local\Microsoft\WindowsApps\winget.exe`) |
| Missing CLIs | `docker`, `docker-compose`, `podman`, `psql`, `redis-server`, `pgbouncer`, `nginx`, `k6` |
| WSL2 Status | `The Windows Subsystem for Linux is not installed.` (`wsl --install` required) |

---

## 2. All 7 Issues, Root Causes, and Exact Fixes

### Issue 1 — SQLAlchemy `asyncpg` + PgBouncer Transaction Pooling
- **Root cause:** `backend/app/db/session.py` only passed `{"command_timeout": ...}` in `connect_args`. Under PgBouncer `pool_mode = transaction`, both `asyncpg`'s internal statement cache (`statement_cache_size=100` default) and SQLAlchemy's `asyncpg` dialect cache (`prepared_statement_cache_size=100` default with sequential `__asyncpg_stmt_N__` names) collide across reused backend connections, causing `DuplicatePreparedStatementError`.
- **Files modified:** [config.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/core/config.py), [session.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/db/session.py), [env.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/alembic/env.py), [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml), [.env.example](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/.env.example).
- **Exact changes:**
  - Added `db_use_pgbouncer: bool = False`, `db_use_null_pool: bool = False`, and `db_statement_cache_size: int | None = Field(default=None, ge=0)` to `Settings`.
  - Added `get_pg_connect_args(url)` setting `statement_cache_size=0` (unless explicitly overridden), `prepared_statement_cache_size=0`, and `prepared_statement_name_func=lambda: f"__asyncpg_{uuid4()}__"` when `db_use_pgbouncer=True`.
  - Updated `_engine_options(url)` to set `poolclass=NullPool` and omit QueuePool-only kwargs (`pool_size`, `max_overflow`, `pool_timeout`, `pool_recycle`) when `db_use_null_pool=True` (avoiding double-pooling behind PgBouncer).
  - Updated `backend/alembic/env.py` to reuse `get_pg_connect_args(settings.database_url)`.
  - Enabled `DB_USE_PGBOUNCER="true"` and `DB_USE_NULL_POOL="true"` on `api`, `analytics-worker-1`, `analytics-worker-2`, and `cleanup-worker` in Compose; `migrate` connects directly to `postgres:5432` with `DB_USE_PGBOUNCER="false"` and `DB_USE_NULL_POOL="true"`.

### Issue 2 — Separate Redis Cache and Streams Infrastructure
- **Root cause:** `docker-compose.yml` defined both `redis-cache` (`allkeys-lru`, ephemeral) and `redis-streams` (`noeviction` + AOF `everysec`), but application settings only had a single `REDIS_URL`, and Compose pointed all services at `redis-streams`. Cache entries and rate limits therefore risked consuming memory on the `noeviction` durable Streams instance.
- **Files modified:** [config.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/core/config.py), [redis_client.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/redis_client.py), [cache/\_\_init\_\_.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/__init__.py), [link_cache.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/link_cache.py), [pubsub.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/pubsub.py), [rate_limiter.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/middleware/rate_limiter.py), [fast_redirect.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/middleware/fast_redirect.py), [auth_service.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/services/auth_service.py), [expiration_worker.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/workers/expiration_worker.py), [analytics_service.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/services/analytics_service.py), [analytics_worker.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/workers/analytics_worker.py), [cleanup_worker.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/workers/cleanup_worker.py), [health.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/api/routes/health.py), [main.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/main.py), [metrics.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/monitoring/metrics.py), [conftest.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/tests/conftest.py), [test_analytics_durability.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/tests/integration/test_analytics_durability.py), [test_extra_coverage.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/tests/integration/test_extra_coverage.py), [test_workers_and_branches.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/tests/integration/test_workers_and_branches.py), [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml), [.env.example](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/.env.example).
- **Exact changes:**
  - Added `redis_cache_url` and `redis_streams_url` (with `effective_redis_cache_url` and `effective_redis_streams_url` falling back to `redis_url`, preserving `memory://` test support).
  - Parameterized `RedisGateway(url_getter=..., name=...)` with separate instances `redis_cache_gateway` (`role="cache"`) and `redis_streams_gateway` (`role="streams"`), keeping `redis_gateway = redis_cache_gateway` as a backward-compatible alias.
  - Added low-cardinality labeled gauges `redis_instance_up{role}` and `redis_instance_circuit_breaker_state{role}` (leaving unlabeled `redis_up` / `redis_circuit_breaker_state` driven by `role="cache"` only so Streams never clobbers cache metrics).
  - Explicitly routed link cache, rate limiting (both FastAPI middleware and `FastRedirectASGIMiddleware`), Pub/Sub invalidation, JWT JTI revocation, and expiration leader locking to `redis_cache_gateway`.
  - Explicitly routed all Redis Streams operations (`xadd`, `xgroup_create`, `xreadgroup`, `xack`, `xautoclaim`, `xlen`, `xpending_count`, DLQ `xadd`) to `redis_streams_gateway`. Cache failure or an open cache circuit breaker does not break Streams ingestion; Streams failure in `durable` mode falls back to the transactional `analytics_outbox` table.
  - Updated `/health/ready` and `/api/ops/stats` to check and expose both `redis_cache` and `redis_streams` (retaining legacy `redis` key for compatibility). Readiness returns HTTP `503` if `redis_cache` fails or if `analytics_backend == "streams"` and `redis_streams` fails.
  - Static check confirmed zero unmigrated `redis_gateway` references in `backend/app/` outside `redis_client.py` and `__init__.py`.
  - Compose retains `redis-cache` (`allkeys-lru`, `--save ""`, `--appendonly no`) and `redis-streams` (`noeviction`, `--appendonly yes`, `--appendfsync everysec`, persistent `redis_streams_data` volume), wiring both `REDIS_CACHE_URL` and `REDIS_STREAMS_URL` into app and worker services.

### Issue 3 — Unique, Stable Analytics Consumer Identity
- **Root cause:** `analytics_consumer_name` defaulted to `f"worker-{os.getpid()}"`, which evaluates to `worker-1` inside separate containers, breaking consumer-group pending-entry ownership and `XAUTOCLAIM` recovery across `analytics-worker` replicas (`deploy.replicas: 2`).
- **Files modified:** [config.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/core/config.py), [main.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/main.py), [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml), [.env.example](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/.env.example).
- **Exact changes:**
  - Updated default factory to `f"worker-{socket.gethostname()}-{os.getpid()}"`.
  - Replaced `analytics-worker` `replicas: 2` in Compose with explicit `analytics-worker-1` (`ANALYTICS_CONSUMER_NAME: analytics-worker-1`) and `analytics-worker-2` (`ANALYTICS_CONSUMER_NAME: analytics-worker-2`) sharing an `x-analytics-worker` YAML anchor so identities remain unique and stable across container restarts.
  - Logged `analytics_consumer_name` at API startup alongside Redis modes.

### Issue 4 — One-Shot Alembic Migrations
- **Root cause:** `api` ran `alembic upgrade head` inside its container startup command with `replicas: 2`, creating concurrent DDL migration races on startup.
- **Files modified:** [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml).
- **Exact changes:**
  - Added dedicated `migrate` service (`restart: "no"`, `command: ["alembic", "upgrade", "head"]`) connecting directly to `postgres:5432` (bypassing PgBouncer) after `postgres` is healthy.
  - Removed `alembic upgrade head` from `api` command and aligned `PROMETHEUS_MULTIPROC_DIR` to `/tmp/prometheus_multiproc` (matching `backend/Dockerfile`, owned by `app:app`).
  - Added `migrate: { condition: service_completed_successfully }` to `depends_on` for `api`, `analytics-worker-1`, `analytics-worker-2`, and `cleanup-worker`.
  - Preserved `pgdata` volume unchanged; `backend/Dockerfile` retains its default CMD as single-container fallback.

### Issue 5 — Redis Pub/Sub Timeout Mismatch and Backoff
- **Root cause:** `CacheInvalidationBus` subscribed via `redis_gateway.client.pubsub()`, inheriting `socket_timeout=1.0`, identical to `get_message(timeout=1.0)`, risking spurious reconnect warnings on idle polls; retry sleep was a flat `2.0s`.
- **Files modified:** [config.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/core/config.py), [redis_client.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/redis_client.py), [pubsub.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/pubsub.py), [.env.example](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/.env.example).
- **Exact changes:**
  - Added `redis_pubsub_poll_timeout_seconds: float = 1.0` and `redis_pubsub_socket_timeout_seconds: float = 5.0` with a `Settings` validator requiring `socket_timeout > poll_timeout`.
  - Added `RedisGateway.create_pubsub_client()` returning a dedicated `redis.Redis` client configured with `socket_timeout=settings.redis_pubsub_socket_timeout_seconds`, `socket_connect_timeout=settings.redis_connect_timeout_seconds`, and `health_check_interval=30` (returns `None` when disabled or in `memory://` mode).
  - Updated `_listen_loop()` to silently continue when `get_message()` returns `None`, apply exponential backoff (`0.5s` doubling up to `30.0s`) on transport errors, close both `pubsub` and dedicated client on shutdown/reconnect, and track `reconnects_total` in `stats()`.
  - **Bug caught & fixed during regression testing:** Initially reset `backoff = 0.5` immediately after `pubsub.subscribe()`, which kept retries pinned at `0.5s` if `get_message()` failed right after subscribe. Moved the reset inside the poll loop so backoff resets only after a `get_message()` poll completes without transport failure.

### Issue 6 — Prometheus & Grafana Observability
- **Root cause:** `monitoring/prometheus.yml` scraped `nginx:80` (hitting only one API replica per scrape), lacked Postgres/Redis exporters, and Grafana had no datasource or dashboard provisioning YAMLs.
- **Files modified / created:** [prometheus.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/prometheus.yml), [alerts.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/alerts.yml), [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml), [datasources/prometheus.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/grafana/provisioning/datasources/prometheus.yml), [dashboards/dashboards.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/grafana/provisioning/dashboards/dashboards.yml), [api_performance.json](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/grafana/dashboards/api_performance.json), [postgresql.json](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/grafana/dashboards/postgresql.json), [redis.json](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/grafana/dashboards/redis.json), [analytics_pipeline.json](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/grafana/dashboards/analytics_pipeline.json).
- **Exact changes:**
  - Switched `stub-api` scrape job from `nginx:80` to `dns_sd_configs` (`names: ["api"]`, `type: A`, `port: 8000`) for Docker Compose v2 bridge DNS (with inline note to use `tasks.api` on Docker Swarm overlay networks).
  - Added `postgres-exporter` (`prometheuscommunity/postgres-exporter:v0.17.1`, port `9187`), `redis-cache-exporter` (`oliver006/redis_exporter:v1.67.0-alpine`, port `9121`), and `redis-streams-exporter` (`oliver006/redis_exporter:v1.67.0-alpine`, port `9121`), with matching Prometheus jobs and low-cardinality `role` labels.
  - Replaced single `RedisDown` alert with `RedisCacheDown` and `RedisStreamsDown` using `redis_instance_up{role=...}`.
  - Added Grafana provisioning datasource (`uid: Prometheus`, matching all dashboards) and file dashboard provider, plus 4 low-cardinality dashboards covering RPS, p50/p95/p99 latency, HTTP 4xx/5xx errors, rate-limit decisions, Postgres active/total/max connections, SQLAlchemy pool usage, Redis ops/sec, L1/L2 & Redis cache hit ratios, memory/evictions, circuit breakers, analytics queue depth, accepted/persisted/deduplicated/rejected/DLQ rates & cumulative counters, flush latency, and retries. Existing `url_shortener.json` overview dashboard retained.

### Issue 7 — Nginx Rate-Limit Profiles & PgBouncer ARM64/Port/Config Compatibility
- **Root cause:** `nginx/nginx.conf` applied `rate=100r/s burst=200 nodelay` unconditionally (throttling single-IP localhost load tests with default Nginx `503`), and `pgbouncer/pgbouncer.ini` specified `listen_port = 6432` while `edoburu/pgbouncer:1.22.1-p0` defaults to internal port `5432` and generates its config from discrete `DB_*` env vars (not a mounted `.ini`).
- **Files modified / created:** [pgbouncer.ini](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/pgbouncer/pgbouncer.ini), [nginx.conf](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/nginx/nginx.conf), [nginx.benchmark.conf](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/nginx/nginx.benchmark.conf), [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml), [.env.example](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/.env.example).
- **Exact changes:**
  - Updated `pgbouncer` in Compose to use explicit `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `AUTH_TYPE: scram-sha-256`, `LISTEN_ADDR: 0.0.0.0`, `LISTEN_PORT: "5432"`, `ADMIN_USERS: postgres`, `POOL_MODE: transaction`, `MAX_CLIENT_CONN: "500"`, `DEFAULT_POOL_SIZE: "60"`, `MIN_POOL_SIZE: "10"`, `RESERVE_POOL_SIZE: "10"`, `RESERVE_POOL_TIMEOUT: "3"`, `SERVER_IDLE_TIMEOUT: "300"`, `IGNORE_STARTUP_PARAMETERS: extra_float_parameters`, mapped `ports: ["6432:5432"]`, with healthcheck `["CMD", "pg_isready", "-h", "127.0.0.1", "-p", "5432", "-U", "postgres"]`.
  - Added `POSTGRES_INITDB_ARGS: "--auth-host=scram-sha-256"` on `postgres` so newly initialized volumes match PgBouncer `AUTH_TYPE: scram-sha-256`.
  - Updated reference `pgbouncer/pgbouncer.ini` to `listen_port = 5432` and `admin_users = postgres` with an explanatory header comment.
  - Kept `nginx/nginx.conf` as the default production/normal protection profile (`rate=100r/s`, `burst=200 nodelay`) and added explicit `limit_req_status 429;`.
  - Added `nginx/nginx.benchmark.conf` (clearly labeled for controlled single-IP local benchmarking only: `rate=50000r/s burst=100000 nodelay`, `limit_req_status 429;`, `/metrics` restricted to localhost/RFC1918), selectable via `${NGINX_CONFIG:-./nginx/nginx.conf}`.

---

## 3. ARM64 Image Compatibility Evidence

Checked against Docker Hub multi-arch image documentation/manifests via web search:

| Service | Image Tag | Multi-Arch ARM64 (`linux/arm64`) | Notes |
|---|---|---|---|
| PgBouncer | `edoburu/pgbouncer:1.22.1-p0` | Verified (`linux/amd64`, `linux/arm64`) | Default internal port `5432`; ships `pg_isready` & `psql`; env-driven config |
| Postgres Exporter | `prometheuscommunity/postgres-exporter:v0.17.1` | Verified (`linux/arm64/v8`) | Port `9187`, `DATA_SOURCE_NAME` env var |
| Redis Exporter | `oliver006/redis_exporter:v1.67.0-alpine` | Verified (`linux/arm64`) | Port `9121`, `REDIS_ADDR` env var |
| PostgreSQL / Redis / Nginx / Prometheus / Grafana | `postgres:16-alpine`, `redis:7-alpine`, `nginx:1.27-alpine`, `prom/prometheus:v2.54.1`, `grafana/grafana:11.2.0` | Official multi-arch images | Live image pulls **not executed** on this host (no Docker CLI) |

---

## 4. PgBouncer Pool Budget Calculation

- PostgreSQL `max_connections`: `200` (minus default `superuser_reserved_connections = 3` → **`197` usable**)
- PgBouncer `DEFAULT_POOL_SIZE` + `RESERVE_POOL_SIZE`: `60 + 10 = 70` max backend connections
- `postgres-exporter`: `~2` connections (connects directly to `postgres:5432`)
- `migrate`: ephemeral one-shot container (exits before `api` and worker services start)
- **Peak steady-state utilization:** `~72 / 197` usable connections (**`36.5%`**, leaving **`63.5%` headroom**)
- Client side: with `DB_USE_NULL_POOL=true`, SQLAlchemy performs no client-side double pooling against PgBouncer (`MAX_CLIENT_CONN=500`).

---

## 5. Regression Tests Added & Verification Results

Added [test_preflight_fixes.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/tests/unit/test_preflight_fixes.py) (7 tests):
1. `test_pgbouncer_connect_args_and_null_pool_options`
2. `test_redis_url_separation_and_fallback`
3. `test_redis_cache_and_streams_gateways_isolated`
4. `test_analytics_consumer_identity_and_multi_worker_xautoclaim`
5. `test_pubsub_socket_timeout_validation_and_client_config`
6. `test_pubsub_idle_poll_no_reconnect_and_backoff_recovery`
7. `test_compose_monitoring_and_pgbouncer_static_invariants`

### Verification Runs Executed

| Check | Result |
|---|---|
| `ruff check app tests loadtest` | **PASS** — `All checks passed!` |
| `python -m py_compile` (`app/`, `tests/`, `alembic/`) | **PASS** — `68` Python modules compiled OK |
| Alembic roundtrip (temp SQLite DB, deleted after) | **PASS** — `upgrade head` (`20260629_0001 -> 20261221_0004`) → `downgrade -1` → `upgrade head` |
| YAML validation (`pyyaml 6.0.5`) | **PASS** — `docker-compose.yml`, `monitoring/prometheus.yml`, `monitoring/alerts.yml`, `datasources/prometheus.yml`, `dashboards/dashboards.yml` |
| JSON dashboard validation | **PASS** — `analytics_pipeline.json` (4 panels), `api_performance.json` (4 panels), `postgresql.json` (4 panels), `redis.json` (4 panels), `url_shortener.json` (6 panels) |
| Nginx static checks | **PASS** — balanced braces, `limit_req_status 429;`, `/metrics` restriction in both `nginx.conf` and `nginx.benchmark.conf` |
| Compose DAG & healthchecks | **PASS** — `0` cycles across `15` services; healthchecks verified on `postgres`, `pgbouncer`, `redis-cache`, `redis-streams` |
| Redis routing audit | **PASS** — `0` unmigrated `redis_gateway` references in `app/` |
| Production `Settings` check | **PASS** — split Redis URLs, PgBouncer + `NullPool`, explicit consumer name |
| Full Pytest suite (`pytest -q`) | **PASS** — **`54 passed in 21.06s`** |
| Test coverage (`--cov=app --cov-fail-under=80`) | **`81.12%`** (`3,462 / 4,268` statements covered, `806` missed; passes repo 80% gate; improved from `80.30%` prior baseline; below aspirational `85%` target primarily due to untested existing branches in `auth_service.py` 50%, `url_service.py` 59%, `links.py` 62%, `admin.py` 62%, `domains.py` 64% outside this preflight fix scope) |
| Temp `.db` cleanup | **PASS** — `0` non-pytest `.db` files remain |

### Not Verified (Blocked)
- `docker compose config` via Docker Compose CLI (not installed)
- Live PostgreSQL 16 + PgBouncer `scram-sha-256` authentication & prepared-statement collision test
- Live dual Redis 7 (`allkeys-lru` vs `noeviction` + AOF `everysec`) & Pub/Sub invalidation
- Live Prometheus DNS-SD scraping of `api` replicas & Grafana UI rendering
- Live Nginx `429` enforcement and failover/restart chaos tests (`validate_real_infra.py`)

---

## 6. Installation Requirements & Commands Once Docker Desktop Is Installed

In an **elevated PowerShell** (requires UAC + reboot):

```powershell
# 1. Install WSL2 + Ubuntu (ARM64) — reboot after completion
wsl --install -d Ubuntu

# 2. Install Docker Desktop (Windows ARM64)
winget install --id Docker.DockerDesktop -e --accept-source-agreements --accept-package-agreements
# Start Docker Desktop and ensure WSL2 backend is enabled in Settings -> General

# 3. Verify binaries
wsl --status
docker version
docker compose version
```

Once Docker Desktop is running (from repository root `C:\Users\karth\.gemini\antigravity\scratch\url-shortener-main`):

```powershell
# 4. Validate resolved Compose config & generate local secrets
docker compose config

$env:POSTGRES_PASSWORD = -join ((1..24) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })
$env:JWT_SECRET_KEY = -join ((1..32) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })
$env:ANALYTICS_IP_HASH_SALT = -join ((1..24) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })

# 5. Start stack with normal Nginx protection profile (default)
docker compose up --build -d
docker compose ps
docker compose logs migrate

# 6. Switch to controlled benchmark Nginx profile ONLY during local load tests
$env:NGINX_CONFIG = "./nginx/nginx.benchmark.conf"
docker compose up -d nginx

# 7. Run real-infrastructure integration validation (refuses SQLite / memory://)
$env:DATABASE_URL = "postgresql+asyncpg://postgres:$env:POSTGRES_PASSWORD@127.0.0.1:5432/url_shortener"
$env:REDIS_URL = "redis://127.0.0.1:6380/0"
$env:TARGET_API_URL = "http://127.0.0.1:8000"
.\backend\.venv\Scripts\python.exe benchmark_reports\postgres_redis\validate_real_infra.py
```

*(Note: Because `15.61 GB` host RAM also runs Windows + desktop apps, close heavy apps or temporarily scale `api` to `1` replica × `2` workers if memory is tight during local testing.)*
