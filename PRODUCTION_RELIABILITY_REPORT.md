# Production Reliability Report — Stub URL Shortener (`v3.0.0`)

**Date:** `2026-12-25` | **Real Docker Compose Fault Suite:** **`BLOCKED`** | **Local Unit/Process Fault Suite:** **`PASS`**

| Reliability Scenario | Local Verification (`SQLite` / mocked Redis) | Real Docker Compose (`fault_injection_real_infra.py`) | Status |
|---|---|---|---|
| PostgreSQL interruption & recovery | N/A | `postgres_outage` (`/health/live=200`, `/health/ready=503 → 200`) | **BLOCKED** |
| Redis cache failure & recovery | Dead-socket fail-open (`5/5` `307`, `/health/ready=503`, CB `"open"`) | `redis_cache_outage` | **PASS** (local) / **BLOCKED** (live) |
| Redis Streams failure & outbox fallback | Phase 12 fix + regression test (`drain_outbox_fallback_once`) | `redis_streams_outage_and_outbox_recovery` | **PASS** (unit) / **BLOCKED** (live) |
| Analytics worker termination & recovery | Hard-kill outbox `500/500` recovered across OS processes | `analytics_worker_hard_kill` (`worker-2` drains 100 clicks) | **PASS** (local) / **BLOCKED** (live) |
| Duplicate event idempotency | Atomic `ON CONFLICT DO NOTHING RETURNING` (`0` dupes) | `analytics_duplicate_event_idempotency` (`3×` `XADD` → `1` row) | **PASS** (unit) / **BLOCKED** (live) |
| Graceful shutdown | `150/150` memory drain (`in_flight_after_stop=0`) | `graceful_api_shutdown` (`SIGTERM` + restart) | **PASS** (local) / **BLOCKED** (live) |
| PgBouncer pool inspection | Config verified (`60+10 << 200`, `NullPool`, `stmt_cache=0`) | `pgbouncer_pool_inspection` (`SHOW POOLS;`) | **PASS** (static) / **BLOCKED** (live) |
| `5m` sustained soak | `446,061` redirects, `0` err, RSS `160→318 MB` (SQLite mmap) | `run_real_infra_validation.sh` (15s sampling) | **WARNING** (local) / **NOT RUN** (live) |
| `15m` / `30m` sustained soaks | Not run | `run_real_infra_validation.sh` (15s sampling) | **NOT RUN** (`BLOCKED`) |

---

## Phase 14B — GitHub Actions Linux Runner Integration (`NOT RUN`)

To unblock real PostgreSQL 16 + dual Redis 7 + PgBouncer + Nginx + fault-injection execution without local Windows Administrator access, Job 2 (`docker-compose-real-infra-benchmark`) has been added to `.github/workflows/integration-postgres-redis.yml` (see [`GITHUB_ACTIONS_INFRA_VALIDATION.md`](GITHUB_ACTIONS_INFRA_VALIDATION.md)). Execution status remains **`NOT RUN`** until you approve pushing a non-`main` branch / triggering `workflow_dispatch`.
