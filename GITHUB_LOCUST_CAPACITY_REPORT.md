# GitHub Actions Distributed Locust Capacity Report

**Status:** **`NOT RUN`** (awaiting approval to push a non-`main` branch / trigger `.github/workflows/integration-postgres-redis.yml`)  
**Hard Runner Cap:** **`100 → 250 → 500 → 1,000` VUs** (`locust_workers=2`, `stage_duration=60s`, `SEED_LINK_COUNT=100000`).  
`2,500`, `5,000`, and `10,000` VUs are **intentionally excluded** from shared GitHub-hosted runners.

| Stage | VUs | Real PG16 + Redis 7 + Nginx (`x86_64` runner) | Historical SQLite WAL Reference (`ARM64` laptop) | Status |
|---:|---:|---|---|---|
| 1 | `100` | Pending workflow artifact | `mixed`: `479.43 RPS`, redir `p95=73 ms` (`Exp 2`) | **NOT RUN** |
| 2 | `250` | Pending workflow artifact | `mixed`: `569.80 RPS`, redir `p95=110 ms` (`Exp 2`) | **NOT RUN** |
| 3 | `500` | Pending workflow artifact | `anon`: `1,059.42 RPS` (`86%` gen CPU `WARNING`) | **NOT RUN** |
| 4 | `1,000` | Pending workflow artifact | TCP hot only: `4,707.8 RPS` (`1w`) | **NOT RUN** |
| 5–7 | `2,500–10,000` | Excluded on shared runner (requires separate SUT + generator VMs) | `c=5,000` saturated locally (`38.61%` err) | **BLOCKED** (needs dedicated hosts) |

## Dedicated Runner Infrastructure Required for `2,500–10,000` VUs
- **SUT VM:** Dedicated Linux host (e.g., 4–8 vCPU, 16–24 GB RAM) running `docker-compose.yml` (`PG16 + PgBouncer + dual Redis 7 + Nginx + API`).
- **Load-Generator VM(s):** 1–2 separate Linux hosts (4 vCPU / 8 GB RAM each) on a private VPC running `locustio/locust:2.32.10` `--master` + `--worker`, targeting internal SUT DNS (`LOADTEST_ENV=staging`, `CONFIRM_STAGING_STRESS=true`).
