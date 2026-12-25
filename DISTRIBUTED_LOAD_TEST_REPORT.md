# Distributed Load Test Report — Stub URL Shortener (`v3.0.0`)

**Date:** `2026-12-25` | **Harness Status:** **`PASS` (offline, `8/8` tests)** | **Live Distributed Runs:** **`NOT RUN` (`BLOCKED`)**

| Target VUs | Load-Gen Topology Needed | Real PG16 + Redis 7 + Nginx Result | Status |
|---:|---|---|---|
| `100` | Compose (`locust-master` + `4×` workers) | — | **NOT RUN** (`BLOCKED`) |
| `250` | Compose (`locust-master` + `4×` workers) | — | **NOT RUN** (`BLOCKED`) |
| `500` | Compose (`locust-master` + `4×` workers) | — | **NOT RUN** (`BLOCKED`) |
| `1,000` | Compose (`locust-master` + `4×` workers) | — | **NOT RUN** (`BLOCKED`) |
| `2,500` | Separate load-generator VM recommended | — | **NOT RUN** (`BLOCKED`) |
| `5,000` | Separate load-generator VM recommended | — | **NOT RUN** (`BLOCKED`) |
| `10,000` | Multi-host load-generator cluster required | — | **NOT RUN** (`BLOCKED`) |

All distributed guardrails (`ALLOWED_LOCAL_HOSTS=nginx,api`, `_is_worker_runner()` report/cleanup guard, `MasterRunner` `stats.total` sync, temporary override keeping `RATE_LIMIT_ENABLED=true`, and fail-closed production caps) are verified offline and ready to run via `bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh`.
