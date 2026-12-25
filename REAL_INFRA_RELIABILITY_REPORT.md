# Real-Infrastructure Reliability & Fault-Injection Report

**Date:** `2026-12-25` | **Status:** **Local Fault Tests `PASS` / Real Docker Compose Fault Suite `BLOCKED`**

---

## 1. Real Bug Fixed in Phase 12 (Before Live Run!)

**Stranded `analytics_outbox` fallback rows in `streams` mode:**
- Under `docker-compose.yml` (`ANALYTICS_BACKEND=streams`, `ANALYTICS_DELIVERY_POLICY=durable`, `ANALYTICS_WORKER_IN_PROCESS=false`), `ClickAnalyticsBuffer.ingest_event()` correctly falls back to PostgreSQL `analytics_outbox` when `redis-streams` is unavailable.
- **Defect found:** Neither [analytics_worker.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/backend/app/workers/analytics_worker.py) nor `ClickAnalyticsBuffer._run_loop()` polled `process_outbox_once()` while `ANALYTICS_BACKEND=streams`, leaving fallback events stranded in `pending` state.
- **Fix verified:** Added `drain_outbox_fallback_once(force=False)` to both loops (throttled to `analytics_outbox_idle_max_ms` = `5 s`; `force=True` on stream exceptions). Verified by `test_streams_mode_drains_outbox_fallback_during_redis_outage` (clicks `1`, raw event `1`, pending outbox `0`).

---

## 2. Fault-Injection Matrix

| Scenario | Local Result (SQLite / `memory://`) | Real Docker Compose (`fault_injection_real_infra.py`) | Status |
|---|---|---|---|
| Outbox hard-kill recovery (fresh OS process) | `500/500` recovered, `0` dupes, `0` pending | Covered by `redis_streams_outage_and_outbox_recovery` | **PASS** (local) / **BLOCKED** (Docker) |
| Graceful in-memory shutdown drain | `150/150` flushed, `in_flight_after_stop=0` | Covered by `graceful_api_shutdown` (`SIGTERM`) | **PASS** (local) / **BLOCKED** (Docker) |
| Redis cache stop / restart | Dead-socket: `/health/live=200`, `/health/ready=503`, `5/5` `307`, CB `"open"` | `redis_cache_outage` | **PASS** (local) / **BLOCKED** (Docker) |
| Redis Streams stop + outbox fallback drain | Unit regression test `PASS` (Phase 12 fix) | `redis_streams_outage_and_outbox_recovery` | **PASS** (unit) / **BLOCKED** (Docker) |
| Analytics worker hard kill (`SIGKILL`) | N/A (in-process locally) | `analytics_worker_hard_kill` (`worker-2` drains 100 clicks) | **BLOCKED** |
| Duplicate `event_id` replay idempotency | Concurrent replay `0` new rows / `0` double-counts | `analytics_duplicate_event_idempotency` (3× `XADD` replay → 1 row, +1 click) | **PASS** (unit) / **BLOCKED** (Docker) |
| PostgreSQL stop + PgBouncer restart | N/A | `postgres_outage` (`/health/live=200`, `/health/ready=503 → 200`) | **BLOCKED** |
| PgBouncer pool observation (30 concurrent) | N/A | `pgbouncer_pool_inspection` (`SHOW POOLS;`) | **BLOCKED** |
| Database connection exhaustion | N/A | Requires dedicated load against PG16 + PgBouncer | **NOT RUN** |

> **Honesty Note:** Zero-data-loss claims for **multi-container PostgreSQL 16 + Redis 7 AOF** are **NOT** yet verified until [fault_injection_real_infra.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/real_infra_phase11/fault_injection_real_infra.py) passes live against Docker Compose.
