# Real-Infrastructure Stability (Soak) Report

**Date:** `2026-12-25` | **Status:** **Local 5-Min Run `WARNING` (SQLite mmap) / Real PG16+Redis 7 Soaks `NOT RUN` (`BLOCKED`)**

---

## 1. Sustained-Load Matrix

| Duration | Environment | Requests | RPS | Latency (`p95`) | Errors | Memory | Reconciliation | Status |
|---|---|---:|---:|---:|---:|---|---|---|
| `5m` (`300s`) | Local SQLite WAL + `memory://` (`c=50`) | `446,061` | `1,454–1,529` | `28.26–35.85 ms` | `0` | `160.4 → 318.1 MB` (SQLite `mmap_size=256 MB`) | `446,048` flushed, `13` in-flight at `0.27s` poll (fixed in `_in_flight_count`) | **WARNING** |
| `5m` | Real PG16 + dual Redis 7 + Nginx (`mixed`) | — | — | — | — | — | — | **NOT RUN** (`BLOCKED`) |
| `15m` | Real PG16 + dual Redis 7 + Nginx (`mixed`) | — | — | — | — | — | — | **NOT RUN** (`BLOCKED`) |
| `30m` | Real PG16 + dual Redis 7 + Nginx (`mixed`) | — | — | — | — | — | — | **NOT RUN** (`BLOCKED`) |
| `60m` | Real PG16 + dual Redis 7 + Nginx (`mixed`) | — | — | — | — | — | — | **NOT RUN** (dedicated Linux VM only) |

---

## 2. Sampling Wired in `run_real_infra_validation.sh`

Once Docker/WSL2 or a Linux VM is available, running `bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh` executes `5m` → `15m` → `30m` sustained distributed Locust runs (half of the last passing stage, clamped `100–500` VUs) and collects every **15 seconds**:
- `docker stats` (per-container CPU%, MemUsage, NetIO)
- `pg_stat_activity` counts by state
- PgBouncer `SHOW POOLS;` and `SHOW STATS;`
- `redis-cache` `INFO memory` / `INFO stats` (hit/miss/evictions)
- `redis-streams` `INFO persistence` / `INFO memory` / `XPENDING`
- `/api/ops/stats` (analytics queue depth, accepted/persisted/rejected/DLQ)

All snapshots are saved under `benchmark_reports/real_infra_phase11/raw/infra_soak_<dur>_t<sec>s.txt`. `SAMPLER_PID` is cleaned up automatically on exit or interrupt.
