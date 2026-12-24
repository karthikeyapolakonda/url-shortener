# Reproducibility Commands

## Suite A — Executed on This Machine (SQLite WAL + `memory://` Fallback)

Run from `C:\Users\karth\.gemini\antigravity\scratch\url-shortener-main`:

```powershell
# 1. Full independent audit runner (3x staged sweep 50-3000 VUs, 6 workloads, 1w/2w/4w/4p scaling, 180s soak + DB persistence check)
.\backend\.venv\Scripts\python.exe -u .\benchmark_audit\audit_runner.py --soak-seconds 180

# 2. Optional Locust headless verification (separate process, 100K DB)
# Start server on :8061 first, then run locust with SHORT_CODES_FILE & LOCUST_MODE=redirect_zipf
.\backend\.venv\Scripts\python.exe -m locust -f .\backend\tests\performance\locustfile.py --headless -u 200 -r 50 -t 10s --host http://127.0.0.1:8061 --csv .\benchmark_audit\locust_reports\audit_locust_200

# 3. Existing pytest suite (unit + integration + concurrency)
Push-Location .\backend
.\.venv\Scripts\ruff.exe check app tests loadtest
.\.venv\Scripts\pytest.exe -v
Pop-Location
```

## Suite B — Blocked Locally (Requires Docker / PostgreSQL 16 / Redis 7)

Install **Docker Desktop** (or WSL2 with Docker Engine) on a Linux or Windows host, then execute from the repo root:

```bash
# 1. Start PostgreSQL 16 + Redis 7 + 2 FastAPI replicas (4 workers each) + Nginx
export POSTGRES_PASSWORD="strong-test-password"
export JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
docker compose up --build -d

# 2. Wait for readiness and verify real PostgreSQL + Redis connectivity
curl -s http://localhost:8000/health/ready
curl -s http://localhost:8000/api/ops/stats | python3 -m json.tool
# Confirm: "redis": {"mode": "redis", ...} (NOT "memory")

# 3. Seed 100,000 rows directly into PostgreSQL and run staged benchmarks from a SEPARATE load-generator host (recommended)
# NOTE: Temporarily raise Nginx limit_req_zone or target internal api ports inside a private test network,
# and lower DB_POOL_SIZE/DB_MAX_OVERFLOW (e.g. 15+20=35 -> 8*35=280 < 400 max_connections) before saturating DB!

# 4. Run k6 or Locust against http://<api-host>:8000
locust -f backend/tests/performance/locustfile.py --headless -u 500 -r 100 -t 60s --host http://<api-host>:8000
```

> **Note:** Before running Suite B at high concurrency, inspect `docker-compose.yml` line 10 (`max_connections=400`) vs `replicas: 2 * WEB_CONCURRENCY=4 * (DB_POOL_SIZE=20 + DB_MAX_OVERFLOW=30) = 400`. Reduce pool sizes or add PgBouncer so Postgres retains admin/migration connection headroom. Also verify `CACHE_PUBSUB_ENABLED=true` invalidates L1 caches across both replicas on `PATCH`/`DELETE`.
