# GitHub Actions Real-Infrastructure Validation (`Phase 14B`)

**Date:** `2026-12-25` | **Workflow Status:** **READY FOR REVIEW — `NOT RUN` (awaiting user approval to commit/push & trigger)**  
**Honesty Rule:** No commit was pushed and no remote GitHub Actions workflow was triggered. Zero PostgreSQL 16 / Redis 7 / PgBouncer / Nginx benchmark numbers exist yet.

---

## 1. Workflow Architecture (Reusing Existing Files — Zero Duplicates)

Updated [`.github/workflows/integration-postgres-redis.yml`](.github/workflows/integration-postgres-redis.yml) into two clean, isolated jobs (with `permissions: contents: read`, `concurrency` cancel-in-progress, explicit timeouts, and zero production secrets):

| Job | Runner | Timeout | Provisions | Key Checks |
|---|---|---|---|---|
| `postgres-redis-integration` | `ubuntu-latest` (`x86_64`) | `15 min` | Service containers: `postgres:16-alpine`, `redis:7-alpine` (`cache` `allkeys-lru`), `redis:7-alpine` (`streams` `noeviction` + AOF) | `STRICT_INFRA_MODE=true`, Alembic `up/down/up`, Lua fence, 2-process atomic Lua RL, Streams `XAUTOCLAIM`, `FOR UPDATE SKIP LOCKED`, Streams outage fallback drain, `EXPLAIN` |
| `docker-compose-real-infra-benchmark` | `ubuntu-latest` (`x86_64`) | `35 min` | Full `docker-compose.yml`: PG16, PgBouncer `1.22.1-p0`, dual Redis 7, Nginx `1.27`, 2× FastAPI (4w), 2× analytics workers, cleanup worker, Prom, Grafana + distributed Locust | Records exact runner `x86_64` arch/CPU/RAM, validates Compose, runs `run_real_infra_validation.sh --skip-soak --max-users 1000 --workers 2`, uploads JSON/CSV/HTML/raw logs (excluding `data/bench_env.sh`), tears down volumes on `always()` |

---

## 2. Three Real CI Bugs Caught & Fixed Before First Execution

1. **Locust container write permission (`UID 1000` vs runner `UID 1001`):** Added `chmod 777 "${LOCUST_OUT_DIR}"` inside `run_real_infra_validation.sh` so `locustio/locust:2.32.10` can write `report.html`, `stats.csv`, and `summary.json` on GitHub-hosted Ubuntu runners.
2. **PgBouncer `scram-sha-256` auth prompt on `SHOW POOLS;`:** Passed `-e PGPASSWORD="${POSTGRES_PASSWORD}"` to `docker compose exec -T pgbouncer psql` in both `run_real_infra_validation.sh` and `fault_injection_real_infra.py`.
3. **Stale Locust containers across progressive stages:** Added `rm -sf locust-master locust-worker` before each stage in `run_real_infra_validation.sh`.

---

## 3. Runner Limits & Safety Controls

- **Architecture note:** GitHub-hosted `ubuntu-latest` runners are typically **`x86_64`** (not ARM64). `runner_hardware.txt` records the exact `uname -m`, CPU count, RAM, and disk on every run.
- **Shared-runner cap:** Workflow and `workflow_dispatch` inputs hard-cap `max_users <= 1000` (`100 → 250 → 500 → 1,000`), `stage_duration` defaults to `60s`, and `locust_workers` defaults to `2`.
- **No `2,500–10,000` VUs on shared runner:** For `2,500–10,000` VUs or `15m`/`30m` soaks, provision a dedicated SUT VM (e.g., 4+ vCPU / 16–24 GB RAM) and separate load-generator host(s) running `locustio/locust:2.32.10`.
- **Backend unit regression note:** `backend/tests/conftest.py` pins SQLite + `memory://`, so the 86 unit tests run in `ci.yml`, while real PG16/Redis 7 tests run in `integration-postgres-redis.yml`.

---

## 4. Exact Steps Once You Approve

1. Review `.github/workflows/integration-postgres-redis.yml` and the diffs in `run_real_infra_validation.sh` / `fault_injection_real_infra.py`.
2. Push to a **non-`main` feature branch** (e.g., `feat/phase14b-ci-infra`) so Render auto-deploy on `main` is **not** triggered.
3. Open a PR to `main` or manually run **Actions → Integration (PostgreSQL 16 + Dual Redis 7) → Run workflow** (`max_users=1000`, `stage_duration=60s`, `locust_workers=2`, `seed_count=100000`).
4. Download the uploaded artifact `real-infra-benchmarks-<run_id>` (30-day retention; contains JSON/CSV/HTML/raw logs, zero secrets) and share it to populate the real benchmark tables.
