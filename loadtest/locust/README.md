# Stub URL Shortener — Production-Safe Locust Load-Testing Framework

This framework tests the **actual implemented FastAPI endpoints** over HTTP with fail-closed production guards, automatic emergency stopping, secret redaction, bounded test-owned data cleanup, and timestamped CSV/HTML/JSON/Markdown reporting.

> **Important distinction:**
> 1. **Locust external load test (this directory):** Measures real HTTP/network/edge/app behavior.
> 2. **Existing TCP concurrency benchmark:** Controlled single-worker `127.0.0.1` throughput/latency suite.
> 3. **Cold-cache stampede test:** Synchronized barrier regression proving `1` DB `SELECT` + `499` coalesced waiters.
> 4. **Failure-injection tests:** Verify crash recovery, retries, DLQ, and cache invalidation fencing.
> 5. **Real infrastructure validation:** `benchmark_reports/postgres_redis/validate_real_infra.py` (PostgreSQL 16 + dual Redis 7).
>
> **HTTP `200`/`307` in Locust never proves PostgreSQL outbox durability or Redis Streams crash recovery.**

---

## 1. Verified Endpoint Inventory (from actual `backend/app/api/routes/*.py`)

| Endpoint | HTTP Method | Authentication | Expected Response | Test Suitability |
|---|---|---|---|---|
| `/{short_code}` | `GET` | None (fast-path ASGI) | `307` + `Location` (or `410` expired, `404` missing, `429` limited) | **Primary redirect load** (do NOT auto-follow) |
| `/{short_code}/unlock` | `POST` | None (form `password`) | `307` + `Location` / `401` / `410` / `429` (`login` 5/min) | Functional/security only (strictly rate-limited) |
| `/health/live` | `GET` | None | `200` `{"status":"ok","checks":{"application":"ok"}}` | Safe liveness check (0 DB / 0 Redis calls) |
| `/health/ready` | `GET` | None | `200` / `503` (pings PG + Redis) | Pre-flight only (avoid polling heavily) |
| `/health` | `GET`/`HEAD` | None | `200` / `503` | Same as `/health/ready` |
| `/api/ops/stats` | `GET` | None (toggle `OPS_STATS_ENABLED`) | `200` runtime telemetry (no secrets/DSNs) | Lightweight watchdog poll (≥15 s interval) |
| `/api/auth/register` | `POST` | None (`register` 3/min) | `201` `Token` / `409` / `429` | Avoid in load runs (creates accounts + rate-limited) |
| `/api/auth/login` | `POST` | Form `username`/`password` (`login` 5/min) | `200` `Token` / `401` / `429` | **Once at start only** (cached JWT) |
| `/api/auth/refresh` | `POST` | Refresh token (`login` 5/min) | `200` `Token` / `401` / `429` | Functional/security only (rotates + revokes) |
| `/api/auth/logout` | `POST` | Bearer JWT | `204` | Functional only |
| `/api/auth/password-reset/request` | `POST` | None (`login` 5/min) | `200` | Avoid in load runs |
| `/api/auth/password-reset/confirm` | `POST` | Reset token (`login` 5/min) | `200` / `400` / `429` | Avoid in load runs |
| `/api/auth/verify-email/request` | `POST` | Bearer JWT only | `200` | Avoid in load runs |
| `/api/auth/verify-email/confirm` | `POST` | Verify token (`login` 5/min) | `200` / `400` / `429` | Avoid in load runs |
| `/api/auth/me` | `GET` | Bearer JWT or `X-API-Key` | `200` `UserOut` / `401` / `429` | Good authenticated read |
| `/api/auth/api-keys` | `POST`/`GET` | Bearer JWT only | `201` / `200` / `403` | Setup only (`POST` returns key once) |
| `/api/auth/api-keys/{key_id}/rotate` | `POST` | Bearer JWT only | `200` / `404` / `403` | Security test only |
| `/api/auth/api-keys/{key_id}` | `DELETE` | Bearer JWT only | `204` / `404` / `403` | Cleanup only |
| `/api/links` | `POST` | JWT or API key (`links:write`) | `201` `LinkOut` / `403` / `429` | Staging write load (capped by `MAX_CREATED_LINKS_PER_RUN`) |
| `/api/links/bulk` | `POST` | JWT or API key (`links:write`) | `201` `LinkBulkCreateOut` (max 100 items) | Staging bulk load (capped) |
| `/api/links/bulk` | `DELETE` | JWT or API key (`links:write`) | `200` `LinkBulkDeleteOut` | Post-run cleanup of **test-owned codes only** |
| `/api/links` | `GET` | JWT or API key (`links:read`) | `200` `LinkListOut` | Good authenticated read |
| `/api/links/{short_code}` | `GET` | JWT or API key (`links:read`) | `200` `LinkOut` / `404` | Good authenticated read (owned codes) |
| `/api/links/{short_code}/qr` | `GET` | JWT or API key (`links:read`) | `200` SVG/PNG | Optional light test only (CPU-heavy) |
| `/api/links/{short_code}` | `PATCH` | JWT or API key (`links:write`) | `200` `LinkOut` / `409` | Controlled update of test-owned links |
| `/api/links/{short_code}` | `DELETE` | JWT or API key (`links:write`) | `204` / `404` | Cleanup only |
| `/api/analytics/summary` | `GET` | JWT or API key (`analytics:read`) | `200` | Analytics read workload |
| `/api/analytics/popular` | `GET` | JWT or API key (`analytics:read`) | `200` | Analytics read workload |
| `/api/analytics/timeseries` | `GET` | JWT or API key (`analytics:read`) | `200` | Analytics read workload |
| `/api/analytics/breakdown` | `GET` | JWT or API key (`analytics:read`) | `200` | Analytics read workload |
| `/api/analytics/export` | `GET` | JWT or API key (`analytics:read`) | `200` CSV | Avoid in heavy load (full export) |
| `/api/analytics/pipeline/reconciliation` | `GET` | Admin JWT | `200` / `403` | Post-run audit only |
| `/api/domains`, `/{id}/verify`, `/{id}` | `POST`/`GET`/`DELETE` | JWT (`verify` rate-limited) | `201`/`200`/`204` | Functional only |
| `/api/abuse/reports` | `POST` | None (`abuse_report` 10/min) | `201` / `429` | Avoid in load runs |
| `/api/admin/*` | various | Admin JWT only | `200`/`201`/`204`/`403` | Never load-test |

*(All `/api/*` routes are also mirrored under `/api/v1/*`.)*

---

## 2. Installation

```bash
pip install -r loadtest/locust/requirements.txt
```
*(In this repo, `locust 2.48.0` is already installed in `backend/.venv`.)*

---

## 3. Environment & Safety Guardrails

Defaults are **fail-closed**:
- `LOADTEST_ENV` defaults to **`local`** (never production).
- `ALLOWED_STAGING_HOSTS` is **empty by default** — unknown staging hosts fail closed.
- Staging and production host allowlists **cannot overlap**.
- Unknown hosts and host/environment mismatches raise `SafetyGuardError` before spawning any user.
- **Production smoke-only rules:** requires `ALLOW_PRODUCTION_LOAD_TEST=true`, exact match in `ALLOWED_PRODUCTION_HOSTS` (TLS `https://`), `LOADTEST_PROFILE=prod_smoke` (or `smoke`), `LOADTEST_WORKLOAD=anonymous`, `MAX_CREATED_LINKS_PER_RUN=0`, **`users <= 5`**, **`spawn_rate <= 1/s`**, **`duration <= 60s`**. All other profiles (`baseline`, `light`, `moderate`, `stress`, `spike`, `soak`) are **rejected**.
- **Staging stress rule:** `LOADTEST_PROFILE=stress` requires `CONFIRM_STAGING_STRESS=true`.
- **Automatic emergency stop:** stops the run cleanly if failure rate exceeds `5%` (after 20 reqs), HTTP `5xx` ≥ 10, connection errors ≥ 10, `p95` > `2,000 ms`, or `LOADTEST_STOP_FILE` exists.
- **Secrets scrubbed** from `summary.json` and `summary.md` (`Bearer` tokens, `stb_*` keys, Redis/Postgres DSN passwords, and configured env secrets).

See [setup_instructions.md](test_data/setup_instructions.md) for creating dedicated test accounts, API keys, and `SHORT_CODES_FILE`.

---

## 4. Load Profiles

| Profile | File | Users | Spawn Rate | Duration | Allowed Environments |
|---|---|---:|---:|---:|---|
| Smoke | `profiles/smoke.conf` | 5 | 1/s | 1m | `local`, `staging` |
| Prod Smoke | `profiles/prod_smoke.conf` | 5 | 1/s | 60s | `production` (explicit opt-in + read-only!) |
| Baseline | `profiles/baseline.conf` | 10 | 2/s | 3m | `local`, `staging` |
| Light | `profiles/light.conf` | 25 | 2/s | 3m | `staging` (or `local`) |
| Moderate | `profiles/moderate.conf` | 50 | 5/s | 3m | `staging` (or `local`) |
| Stress | `profiles/stress.conf` | 100 | 5/s | 2m | `staging` (**`CONFIRM_STAGING_STRESS=true`**) |
| Soak | `profiles/soak.conf` | 25 | 1/s | 30m | `staging` only |

---

## 5. Exact Run Commands

### Local Smoke (Linux / macOS)
```bash
LOADTEST_ENV=local \
LOCUST_HOST=http://127.0.0.1:8000 \
LOADTEST_PROFILE=smoke \
LOADTEST_WORKLOAD=anonymous \
SHORT_CODES_FILE=loadtest/locust/test_data/local_codes.json \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/smoke.conf
```

### Local Smoke (Windows PowerShell)
```powershell
$env:LOADTEST_ENV="local"
$env:LOCUST_HOST="http://127.0.0.1:8000"
$env:LOADTEST_PROFILE="smoke"
$env:LOADTEST_WORKLOAD="anonymous"
$env:SHORT_CODES_FILE="loadtest/locust/test_data/local_codes.json"
.\backend\.venv\Scripts\locust.exe -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/smoke.conf
```

### Staging Profiles (replace `YOUR-STAGING-HOST` with a dedicated non-production backend)
```bash
# Staging Smoke
LOADTEST_ENV=staging ALLOWED_STAGING_HOSTS=YOUR-STAGING-HOST \
LOCUST_HOST=https://YOUR-STAGING-HOST LOADTEST_PROFILE=smoke LOADTEST_WORKLOAD=mixed \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/smoke.conf

# Staging Baseline
LOADTEST_ENV=staging ALLOWED_STAGING_HOSTS=YOUR-STAGING-HOST \
LOCUST_HOST=https://YOUR-STAGING-HOST LOADTEST_PROFILE=baseline LOADTEST_WORKLOAD=mixed \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/baseline.conf

# Staging Light
LOADTEST_ENV=staging ALLOWED_STAGING_HOSTS=YOUR-STAGING-HOST \
LOCUST_HOST=https://YOUR-STAGING-HOST LOADTEST_PROFILE=light LOADTEST_WORKLOAD=mixed \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/light.conf

# Staging Moderate
LOADTEST_ENV=staging ALLOWED_STAGING_HOSTS=YOUR-STAGING-HOST \
LOCUST_HOST=https://YOUR-STAGING-HOST LOADTEST_PROFILE=moderate LOADTEST_WORKLOAD=mixed \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/moderate.conf

# Staging Stress (requires CONFIRM_STAGING_STRESS=true)
LOADTEST_ENV=staging ALLOWED_STAGING_HOSTS=YOUR-STAGING-HOST CONFIRM_STAGING_STRESS=true \
LOCUST_HOST=https://YOUR-STAGING-HOST LOADTEST_PROFILE=stress LOADTEST_WORKLOAD=mixed \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/stress.conf

# Staging Soak (30 min)
LOADTEST_ENV=staging ALLOWED_STAGING_HOSTS=YOUR-STAGING-HOST \
LOCUST_HOST=https://YOUR-STAGING-HOST LOADTEST_PROFILE=soak LOADTEST_WORKLOAD=mixed \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/soak.conf
```

### Production Smoke-Only (NOT recommended routinely — explicit opt-in required)
```bash
ALLOW_PRODUCTION_LOAD_TEST=true \
LOADTEST_ENV=production \
LOCUST_HOST=https://url-shortener-backend-lrz2.onrender.com \
LOADTEST_PROFILE=prod_smoke \
LOADTEST_WORKLOAD=anonymous \
MAX_CREATED_LINKS_PER_RUN=0 \
locust -f loadtest/locust/locustfile.py --config loadtest/locust/profiles/prod_smoke.conf
```

---

## 6. How to Stop a Running Test
- Press `Ctrl+C` (allows `@events.quitting` to write reports & clean up test-owned links), **OR**
- Touch the configured stop file (`New-Item loadtest/locust/STOP` / `touch loadtest/locust/STOP`) when `LOADTEST_STOP_FILE` is set — the watchdog calls `runner.quit()` gracefully within 2 seconds.

---

## 7. Reading Reports
Every run creates `loadtest/locust/reports/<YYYY-MM-DD_HHMMSS>_<env>_<profile>/`:
- `summary.md` — human-readable verdict (`PASS`, `WARNING`, `FAIL`), percentiles, HTTP status breakdown, threshold notes, cleanup status, and limitations
- `summary.json` — machine-readable summary (CI-friendly)
- `report.html` — Locust interactive HTML report
- `stats.csv`, `stats_history.csv`, `failures.csv` — raw Locust CSV files

---

## 8. Protecting Neon, Upstash & Render Free Quotas
- **Render Free (`0.1 CPU`, `512 MB` RAM):** even 5–10 req/s can saturate CPU; expect `429` once you exceed `REDIRECT_RATE_LIMIT_PER_MINUTE` (`120/min` per IP).
- **Upstash Free (`500,000 cmds/mo`):** 1,000 requests/min × 10 min ≈ 10K–20K commands; keep `soak` and `stress` strictly off production Upstash.
- **Neon Free:** write-heavy tests create rows + WAL + compute wakeups; always cap `MAX_CREATED_LINKS_PER_RUN` and enable `CLEANUP_CREATED_LINKS=true`.
- **Keep `COLLECT_OPS_STATS=false` in production** so telemetry polling does not add extra load.

---

## 9. Running Framework Unit Tests (Offline)
```bash
pytest loadtest/locust/tests -v --no-cov
ruff check loadtest/locust
```
*(In PowerShell: `.\backend\.venv\Scripts\pytest.exe loadtest/locust/tests -v --no-cov -o pythonpath=.`)*
