# Distributed Locust Benchmark Report

**Date:** `2026-12-25` | **Status:** **Framework `PASS` (offline) / Live Distributed Runs `NOT RUN` (`BLOCKED`)**  
**Honesty Notice:** Zero distributed multi-container or multi-host Locust benchmarks executed against PostgreSQL 16 / Redis 7 / Nginx because Docker/WSL2 is unavailable.

---

## 1. Distributed Harness Fixes Completed (Phases 11–12)

- [docker-compose.locust.yml](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/loadtest/locust/docker-compose.locust.yml): Opt-in `--profile loadtest` override sharing the root Compose network, fixing `ALLOWED_LOCAL_HOSTS=nginx,api`, mounting `codes.json` and shared report dir, disabling worker cleanup/ops polling.
- [locustfile.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/loadtest/locust/locustfile.py): `_is_worker_runner()` prevents workers from clobbering master reports; `MasterRunner` syncs `telemetry.total_requests` / `failed_requests` from `environment.stats.total`.
- [run_real_infra_validation.sh](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/run_real_infra_validation.sh): Preserves `RATE_LIMIT_ENABLED=true` while raising single-IP limits via a temporary override file (deleted on exit) so Redis rate-limiter overhead is genuinely exercised without false NAT `429`s.
- Tests: `loadtest/locust/tests/test_framework.py` — **`8 passed`**.

---

## 2. Progressive Stage Matrix (`100` → `10,000` VUs)

| Stage | Target VUs | Single-Host SQLite WAL Reference (Locust `gevent`, 1w) | Distributed PG16 + Redis 7 + Nginx | Status |
|---:|---:|---|---|---|
| 1 | `100` | `mixed`: `479.43 RPS`, `p95=73 ms` redirect (`Exp 2`) / `anon`: `1,788.53 RPS` (`85%` gen CPU) | Pending | **NOT RUN** (`BLOCKED`) |
| 2 | `250` | `mixed`: `569.80 RPS`, `p95=110 ms` redirect (`Exp 2`) / `anon`: `1,503.23 RPS` (`91%` gen CPU) | Pending | **NOT RUN** (`BLOCKED`) |
| 3 | `500` | `anon`: `1,059.42 RPS`, `p95=560 ms` (`WARNING`, `86%` gen CPU) | Pending | **NOT RUN** (`BLOCKED`) |
| 4 | `1,000` | TCP hot only: `4,707.8 RPS` (`1w`) / `8,707.3` (`2p`) | Pending | **NOT RUN** (`BLOCKED`) |
| 5 | `2,500` | Not run | Separate load-gen VM recommended | **NOT RUN** (`BLOCKED`) |
| 6 | `5,000` | TCP hot saturated (`38.61%` err, `1,139/5,000` sockets) | Separate load-gen VM recommended | **NOT RUN** (`BLOCKED`) |
| 7 | `10,000` | `BLOCKED` | Multi-host load-gen required | **NOT RUN** (`BLOCKED`) |

---

## 3. Load-Generator Sizing Note

On this laptop (`8` cores, `15.61 GB` total / **`4.12 GB` free** RAM at probe), running `2×` API (`4` workers each) + PG16 + dual Redis + workers + Nginx + Prom + Grafana + `4×` Locust workers on the **same** CPU creates load-generator contention above ~`500–1,000` VUs. Do not treat single-laptop saturation as the backend's production ceiling.
