# Phase 11: Real Production Infrastructure Validation Package

**Date:** `2026-12-25` | **Base Commit:** `ccd3260` (uncommitted local hardening/optimizations)  
**Target Stack:** PostgreSQL 16 + PgBouncer (`1.22.1-p0`) + Dual Redis 7 (`cache` + AOF `streams`) + Nginx (`1.27-alpine`) + 2× FastAPI (`4` workers each) + 2× Analytics Workers + Cleanup Worker + Prometheus + Grafana + Distributed Locust (`2.32.10`).

> **Strict Honesty Notice:** Live execution of PostgreSQL 16, Redis 7, PgBouncer, Nginx, and distributed Locust is **`BLOCKED`** on the current Windows 11 Home ARM64 workstation because WSL2 and Docker Desktop are not installed. **Zero** PostgreSQL/Redis benchmark numbers have been fabricated, and **zero** SQLite/`memory://` results are substituted for real-infrastructure results.

---

## 1. Environment Diagnosis (Verified on Host)

| Check | Measured Value | Status |
|---|---|---|
| Hardware | HP OmniBook 3 Laptop 14-hz0xxx, `Snapdragon(R) X - X126100` | Verified |
| OS & Architecture | `Microsoft Windows 11 Home Single Language` (`10.0.26300`, Build `26300`, `ARM64`) | Verified |
| CPU / RAM / Free Disk | `8` physical / `8` logical cores, `15.61 GB` RAM, `361.14 GB` free disk | Verified |
| HypervisorPresent | `True` (hardware virtualization active; supports WSL2) | Verified |
| Current Shell Privilege | `IsAdministrator: False` (cannot auto-install OS features) | Blocker |
| WSL2 (`wsl --list --verbose`) | *"The Windows Subsystem for Linux is not installed."* | **BLOCKED** |
| Docker Desktop | Not installed (available on `winget` as `Docker.DockerDesktop 4.103.0`) | **BLOCKED** |

Read-only re-check script: [setup_windows_arm64.ps1](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/setup_windows_arm64.ps1)

---

## 2. ARM64 Multi-Arch Container & Wheel Compatibility Matrix

All 10 container images in `docker-compose.yml` and `loadtest/locust/docker-compose.locust.yml` publish native `linux/arm64` manifests (zero QEMU emulation required on Snapdragon X or AWS Graviton / Oracle Ampere A1):

| Service | Image Tag | Native `linux/arm64` | Role / Key Policy |
|---|---|---|---|
| `api`, `migrate`, `analytics-worker-1/2`, `cleanup-worker` | `python:3.12-slim` (multi-stage build) | **YES** | Debian glibc; `asyncpg`, `greenlet`, `argon2-cffi`, `pydantic-core` publish `manylinux` `aarch64` Python 3.12 wheels |
| `postgres` | `postgres:16-alpine` | **YES** | `scram-sha-256`, `max_connections=200`, `shared_buffers=256MB` |
| `pgbouncer` | `edoburu/pgbouncer:1.22.1-p0` | **YES** | `transaction` pool, `DEFAULT_POOL_SIZE=60`, `RESERVE_POOL_SIZE=10` |
| `redis-cache` | `redis:7-alpine` | **YES** | `allkeys-lru`, `256mb`, persistence off |
| `redis-streams` | `redis:7-alpine` | **YES** | `noeviction`, `512mb`, `appendonly yes`, `appendfsync everysec` |
| `nginx` | `nginx:1.27-alpine` | **YES** | Reverse proxy, `/health/live` healthcheck, `/metrics` RFC1918 ACL |
| `postgres-exporter` | `prometheuscommunity/postgres-exporter:v0.17.1` | **YES** | PG16 pool/query telemetry |
| `redis-cache-exporter` / `redis-streams-exporter` | `oliver006/redis_exporter:v1.67.0-alpine` | **YES** | Dual Redis telemetry |
| `prometheus` | `prom/prometheus:v2.54.1` | **YES** | Metrics scraping & alert rules |
| `grafana` | `grafana/grafana:11.2.0` | **YES** | Pre-provisioned dashboards (`:3001`) |
| `locust-master` / `locust-worker` | `locustio/locust:2.32.10` | **YES** | Opt-in `--profile loadtest` distributed generator |

---

## 3. Defects Found & Fixed in the Distributed Load-Test Harness (Phase 11)

1. **`ALLOWED_LOCAL_HOSTS` mismatch (`loadtest/locust/docker-compose.locust.yml`):** `LOCUST_HOST=http://nginx:80` failed `environment_guard.py` because `nginx` was not in `ALLOWED_LOCAL_HOSTS`, and the standalone Compose file did not share the root stack's network. Rewritten as a `--profile loadtest` Compose override compatible with `docker-compose.yml`, setting `ALLOWED_LOCAL_HOSTS: ${ALLOWED_LOCAL_HOSTS:-nginx,api}` and forwarding credentials/data/report volume mounts.
2. **Distributed Locust worker report clobbering (`loadtest/locust/locustfile.py`):** In `--master`/`--worker` mode, workers previously ran `_on_quitting()`, duplicating cleanup and overwriting master reports; meanwhile master's `telemetry.total_requests` remained `0` because `@events.request` fires on workers. Fixed via `_is_worker_runner()` guard and syncing `telemetry.total_requests` / `failed_requests` from `environment.stats.total`.
3. **Single-IP rate-limit trap during Compose benchmarking:** `docker-compose.yml` loads `backend/.env.example`, which defaults `REDIRECT_RATE_LIMIT_PER_MINUTE=120`. `run_real_infra_validation.sh` preserves safe defaults during initial PG16/Redis verification, then writes a temporary `benchmark_env.override.yml` that keeps `RATE_LIMIT_ENABLED=true` (still exercising the Redis `INCR`/`EXPIRE` hot path!) while raising per-IP caps and setting `ACCESS_TOKEN_EXPIRE_MINUTES=120` for 30-minute soaks. The override file is deleted automatically on exit and production defaults are restored.

---

## 4. Two Supported Paths to Unblock Live Execution

### Path A — Local Windows 11 Home ARM64 (WSL2 + Docker Desktop)
Windows 11 Home requires the WSL2 backend (Hyper-V standalone VMs are not included in Home edition). Run **manually** in an **Administrator PowerShell** window:

```powershell
# 1. Inspect current state (read-only)
powershell -ExecutionPolicy Bypass -File benchmark_reports\real_infra_phase11\setup_windows_arm64.ps1

# 2. Install WSL2 (reboot Windows when prompted)
wsl --install --no-distribution

# 3. After reboot, install Ubuntu 24.04
wsl --install -d Ubuntu-24.04

# 4. Cap WSL2 memory so Docker does not starve the 15.61 GB Windows host
@"
[wsl2]
memory=8GB
processors=6
swap=4GB
localhostForwarding=true
"@ | Set-Content -Path "$HOME\.wslconfig" -Encoding UTF8
wsl --shutdown

# 5. Install Docker Desktop ARM64 (4.103.0 confirmed on winget)
winget install --id Docker.DockerDesktop --accept-source-agreements --accept-package-agreements
```

Start Docker Desktop → **Settings → General → Use the WSL 2 based engine** → **Settings → Resources → WSL Integration → Enable `Ubuntu-24.04`**.

> **RAM Budget Note (8 GB WSL2 cap):** The full stack (`2×` API × `4` workers + PG16 + dual Redis + 2× analytics workers + cleanup + Nginx + Prom + Grafana + exporters + 4× Locust workers) typically requires ~3.5–5.0 GB RSS. For `5,000–10,000` VUs, either increase WSL2 memory or run Locust workers from a **separate host**.

### Path B — Dedicated Linux ARM64 / x86_64 Cloud VM (Recommended for `2,500–10,000` VUs & `30m` Soak)
Use a separate **SUT VM** (e.g., Oracle Cloud Always Free Ampere A1 4 OCPU / 24 GB RAM, or AWS `c7g.2xlarge` / `c6i.2xlarge`) and ideally a second **load-generator VM** so Locust CPU never caps application RPS:

```bash
# On Ubuntu 24.04 VM: install Docker Engine + Compose v2
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 python3-venv curl openssl
sudo usermod -aG docker "$USER" && newgrp docker

# Verify native architecture
docker info --format '{{.Architecture}} {{.ServerVersion}} CPUs={{.NCPU}}'

# Create local venv for validation/seeder/fault-injection scripts
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt httpx

# Run full Phase 11 suite (skips 15m/30m soak first for quick verification)
bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh --skip-soak --max-users 1000

# Full progression + 15m & 30m soak (only when host resources permit)
bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh
```

> **Optional Separate Load-Generator Host:** On the generator VM, set `LOADTEST_ENV=staging`, `ALLOWED_STAGING_HOSTS=<sut-private-ip>`, `CONFIRM_STAGING_STRESS=true`, and run `locustio/locust:2.32.10` pointing at `https://<sut-private-host>` (or internal private VPC tunnel), never at public Render/Neon/Upstash/Vercel endpoints.

---

## 5. Package Deliverables & Scripts

| File | Purpose | Safety Guard |
|---|---|---|
| [setup_windows_arm64.ps1](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/setup_windows_arm64.ps1) | Read-only Windows 11 ARM64 diagnostic + port check + `.wslconfig` template | Zero installs / zero reboots |
| [run_real_infra_validation.sh](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/run_real_infra_validation.sh) | Turnkey PG16 + dual Redis 7 + PgBouncer + Nginx + Alembic + fault injection + distributed Locust runner | Ephemeral secrets, restores default Compose config on exit |
| [seed_real_infra.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/seed_real_infra.py) | Idempotent `100,000` URL + `50` expired URL + scoped API key seeder | Refuses SQLite; writes `bench_env.sh` mode `0600`; zero secrets printed |
| [fault_injection_real_infra.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/fault_injection_real_infra.py) | Stops `redis-cache`, stops `redis-streams`, kills `analytics-worker-1`, stops `postgres` + restarts `pgbouncer` | Localhost only; requires real dual Redis 7 (`mode == "redis"`) |
| [validate_real_infra.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/postgres_redis/validate_real_infra.py) | Existing PG16/Redis 7/PgBouncer/auth/cache/RBAC/`EXPLAIN` validator | Refuses SQLite and `memory://` |
| [docker-compose.locust.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/loadtest/locust/docker-compose.locust.yml) | Opt-in distributed Locust override (`--profile loadtest`) | `ALLOWED_LOCAL_HOSTS=nginx,api`; worker report/cleanup guard |

---

## 6. Phase 11 Classification Matrix & Baseline Comparison Template

*Historical SQLite WAL + `memory://` columns come from verified local reports under `benchmark_reports/capacity/` and `benchmark_reports/reliability/`. PG16 + Redis 7 columns stay **`BLOCKED` / `NOT RUN`** until `run_real_infra_validation.sh` executes on Docker/Linux.*

| Test / Stage | Verified Local Baseline (SQLite WAL + `memory://`, Win ARM64) | Real PG16 + Redis 7 + PgBouncer + Nginx | Phase 11 Status |
|---|---:|---:|---|
| Environment diagnosis & ARM64 image audit | Win 11 Home ARM64, 8c, 15.61 GB | 10/10 images + Python 3.12 wheels native `linux/arm64` | **PASS** (offline) |
| WSL2 & Docker Engine runtime | Not installed | Required for live Compose execution | **BLOCKED** |
| `STRICT_INFRA_MODE=true` unit guard | Rejects SQLite & `memory://` (`85/85` pytest, `87.64%` cov) | Live container verification pending | **PASS** (unit) / **BLOCKED** (live) |
| Compose YAML + Locust override + guard tests | Validated offline (`docker-compose.yml` + `docker-compose.locust.yml`) | Live container startup pending | **PASS** (static) / **BLOCKED** (live) |
| Alembic `upgrade` / `downgrade -1` / `upgrade` | Tested on SQLite | Pending on PG16 via one-shot `migrate` service | **BLOCKED** |
| `validate_real_infra.py` (PG16 + dual Redis 7 + PgBouncer) | N/A (refuses SQLite/`memory://`) | Pending | **BLOCKED** |
| Real Redis `allkeys-lru` vs `noeviction` + AOF check | N/A | Pending | **BLOCKED** |
| Fault: `redis-cache` stop (fail-open `307`, ready `503`) | Local dead-socket `PASS` (`5/5` `307`, `503`) | Live container stop/start pending | **BLOCKED** |
| Fault: `redis-streams` stop (outbox fallback) | Local outbox hard-kill `500/500 PASS` | Live container stop/start pending | **BLOCKED** |
| Fault: `analytics-worker-1` hard kill + worker-2 drain | N/A (`memory` in-process only locally) | Pending | **BLOCKED** |
| Fault: `postgres` stop + `pgbouncer` restart recovery | N/A | Pending | **BLOCKED** |
| Distributed Locust `mixed` — `100` VUs | `479.43 RPS`, `breakdown` p50 `18 ms` (single-host) | Pending | **NOT RUN** (`BLOCKED`) |
| Distributed Locust `mixed` — `250` VUs | `569.80 RPS`, `p95=110 ms` redirect (single-host) | Pending | **NOT RUN** (`BLOCKED`) |
| Distributed Locust `mixed` — `500` VUs | Single-host gevent saturated (`anon_c500` `91%` gen CPU) | Pending | **NOT RUN** (`BLOCKED`) |
| Distributed Locust `mixed` — `1,000` VUs | TCP hot L1 only: `4,707.8 RPS` (`1w`) / `8,707.3` (`2p`) | Pending | **NOT RUN** (`BLOCKED`) |
| Distributed Locust `mixed` — `2,500` VUs | Not run on Locust | Pending (separate load-gen recommended) | **NOT RUN** (`BLOCKED`) |
| Distributed Locust `mixed` — `5,000` VUs | TCP hot L1 saturated (`38.61%` err, `1,139/5,000` sockets) | Pending (separate load-gen recommended) | **NOT RUN** (`BLOCKED`) |
| Distributed Locust `mixed` — `10,000` VUs | `BLOCKED` locally | Pending (multi-host load-gen required) | **NOT RUN** (`BLOCKED`) |
| Sustained Soak — `15m` | `5m` local SQLite: `446,061` redirects, `0` err | Pending | **NOT RUN** (`BLOCKED`) |
| Sustained Soak — `30m` | Not run | Pending | **NOT RUN** (`BLOCKED`) |

---

## 7. Security & Operational Reminders

- Do **not** run `run_real_infra_validation.sh` or `docker-compose.locust.yml` against live Render, Neon, Upstash, or Vercel endpoints.
- Rotate the Upstash Redis password pasted earlier in conversation history before using real production Redis credentials.
- Do **not** commit `benchmark_reports/real_infra_phase11/data/bench_env.sh` or `raw/` logs containing private IPs/metrics without review; keep secrets out of Git.
- Verify no unintended push to `main` (which auto-deploys on Render).
