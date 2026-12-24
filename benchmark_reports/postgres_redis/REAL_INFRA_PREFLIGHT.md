# Final Production Infrastructure Validation — Blocker & Pre-Flight Report

**Status:** **BLOCKED — NOT EXECUTED** (no real PostgreSQL 16, Redis 7, PgBouncer, Nginx, or Docker runtime is installed on this Windows 11 ARM64 workstation, and the current shell is non-elevated).

Per project rules, **zero** SQLite WAL or `InMemoryRedis` results are reported as PostgreSQL/Redis results, and no feature code was rewritten.

---

## 1. Verified Machine State

| Check | Result | Impact |
|---|---|---|
| OS & Arch | Windows 11 Home Single Language, Build `26300`, **ARM64** (`Snapdragon X - X126100`, 8 cores) | Native `redis-server` is not officially shipped for Windows ARM64; **Docker Desktop on WSL2 (Linux ARM64 containers)** is the safest path. |
| RAM | `15.61 GB` total / **`3.52 GB` currently free** | Close heavy desktop apps before running the full 12-container Compose stack (or run scaled-down `1` API replica × `2` workers for local testing). |
| Disk (`C:`) | `356.98 GB` free | Plenty of space for WSL2 + Docker images + 100K Postgres data. |
| Admin / Elevation | `IsAdmin: False` | Cannot enable WSL Windows features or install Docker Desktop silently from this session (requires UAC + reboot). |
| Virtualization | `HypervisorPresent: True`; `VirtualMachinePlatform` **Enabled** (`InstallState=1`); `Microsoft-Windows-Subsystem-Linux` **Disabled** (`InstallState=2`) | WSL2 install still required (`wsl --status` exit `50`). |
| Installed Binaries | `docker`, `docker-compose`, `podman`, `psql`, `pg_ctl`, `postgres`, `redis-server`, `redis-cli`, `memurai`, `pgbouncer`, `nginx`, `k6`, `choco`, `scoop` = **ALL MISSING** | `winget` is available, `wsl.exe` stub is present. |
| Listening Ports | `5432`, `6379`, `6380`, `6432`, `8000`, `9090`, `3001` = **all closed** | No remote/local DB or Redis daemon running. |

---

## 2. Static Pre-Flight Bugs Caught in Existing Configs (Fix BEFORE Running Real Stack)

Inspecting [docker-compose.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docker-compose.yml), [session.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/db/session.py), [pubsub.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/cache/pubsub.py), [nginx.conf](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/nginx/nginx.conf), and [prometheus.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/monitoring/prometheus.yml) uncovered **7 concrete issues** that would break or degrade real PostgreSQL + PgBouncer + dual-Redis execution:

1. **`asyncpg` + PgBouncer `transaction` mode prepared-statement crash (`session.py` line 32):**
   - `connect_args={"command_timeout": ...}` omits `statement_cache_size: 0` (and `prepared_statement_cache_size: 0`). Under PgBouncer `POOL_MODE=transaction`, backend connection reuse triggers `DuplicatePreparedStatementError`.
2. **Unused `redis-cache` service (`docker-compose.yml` line 43 & 95):**
   - `redis-cache` (`allkeys-lru`) is declared, but `api`, `analytics-worker`, and `cleanup-worker` all set `REDIS_URL=redis://redis-streams:6379/0` (`noeviction` + AOF `everysec`). There is no separate `REDIS_STREAMS_URL` setting yet, so cache entries & rate limits share the `noeviction` Streams instance and risk OOM.
3. **Duplicate `analytics_consumer_name` across `analytics-worker` replicas (`config.py` line 90 & `docker-compose.yml` line 152):**
   - Defaults to `f"worker-{os.getpid()}"`, which evaluates to `worker-1` inside **both** Docker containers — breaking per-replica PEL tracking during `XAUTOCLAIM` recovery. Set `ANALYTICS_CONSUMER_NAME` per replica (e.g., via hostname).
4. **Concurrent `alembic upgrade head` race (`docker-compose.yml` line 114):**
   - `api` has `replicas: 2`, so both containers execute DDL migrations simultaneously at startup. Move migrations into a one-shot `migrate` service (`condition: service_completed_successfully`).
5. **Pub/Sub `socket_timeout` equals `get_message(timeout=1.0)` (`redis_client.py` + `pubsub.py` line 101):**
   - `socket_timeout=1.0` matches `pubsub.get_message(timeout=1.0)`, which can trigger spurious `TimeoutError` reconnect warnings every second on idle channels.
6. **Prometheus scrape target & Grafana provisioning (`monitoring/`):**
   - `prometheus.yml` scrapes `nginx:80` (round-robins to only 1 of 2 `api` replicas per scrape). Grafana lacks `/etc/grafana/provisioning/` datasource/dashboard YAML files, so dashboards won't auto-load on first boot.
7. **Nginx single-IP `limit_req` (`nginx/nginx.conf` line 18):**
   - `rate=100r/s burst=200 nodelay` will return `503` during single-IP localhost load tests unless bypassed/raised in the benchmark override.

Also verify `edoburu/pgbouncer:1.22.1-p0` publishes a `linux/arm64` image manifest on Snapdragon X ARM64 (and note `pgbouncer/pgbouncer.ini` sets port `6432` while the `edoburu` image defaults to `5432` and doesn't mount that `.ini`).

---

## 3. Safest Setup Instructions (Windows 11 ARM64)

Run in an **Elevated (Run as Administrator) PowerShell**:

```powershell
# 1. Enable WSL2 and install Ubuntu (ARM64) — requires reboot
wsl --install -d Ubuntu

# 2. After reboot, install Docker Desktop (Windows ARM64 build)
winget install --id Docker.DockerDesktop -e --accept-source-agreements --accept-package-agreements
# Reboot / start Docker Desktop and verify WSL2 backend is enabled in Settings -> General

# 3. Verify real binaries are available
wsl --status
docker version
docker compose version
```

Once installed (and after closing heavy desktop apps to free RAM above 6–8 GB), fix the 7 pre-flight items above, then run:

```bash
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export JWT_SECRET_KEY="$(openssl rand -hex 32)"
export ANALYTICS_IP_HASH_SALT="$(openssl rand -hex 24)"
docker compose up --build -d

# Run real-infra integration check (refuses SQLite / memory://)
DATABASE_URL="postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@127.0.0.1:5432/url_shortener" \
REDIS_URL="redis://127.0.0.1:6380/0" \
TARGET_API_URL="http://127.0.0.1:8000" \
python benchmark_reports/postgres_redis/validate_real_infra.py
```

*(Alternatively, run Sections 2–5 on a Linux x86_64/ARM64 cloud VM with 4+ vCPU / 8+ GB RAM and Docker Engine, where `epoll` and separate client/server load-generator hosts eliminate Windows laptop thermal/port artifacts.)*

---

## 4. Infrastructure Phase Checklist

| Validation Phase | Status | Reason |
|---|---|---|
| 1. Environment inspection | **DONE** | Verified ARM64 Windows 11, 3.52 GB free RAM, 357 GB free disk, `IsAdmin=False`, missing daemons |
| 2. Real Postgres + Redis + PgBouncer + Workers | **BLOCKED** | Docker/WSL2/Postgres/Redis/PgBouncer/Nginx not installed |
| 3. Real-infra integration checks | **BLOCKED** | Requires running stack; validation harness ready in [validate_real_infra.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/postgres_redis/validate_real_infra.py) |
| 4. Real-infra performance + 30-min soak | **BLOCKED** | Requires running stack |
| 5. Live failure/restart chaos tests | **BLOCKED** | Requires running containers (`docker restart redis-streams`, `docker restart postgres`, `docker kill analytics-worker`) |
