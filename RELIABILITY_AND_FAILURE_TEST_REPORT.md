# Reliability & Failure-Injection Test Report — Stub URL Shortener (`v3.0.0`)

**Raw Evidence:** [reliability_results.json](benchmark_reports/reliability/reliability_results.json) · [edge_cases_locust.json](benchmark_reports/reliability/edge_cases_locust.json) · `backend/tests/integration/test_cache_and_failure_injection.py` · `backend/tests/security/test_audit_regressions.py`

> **Environment Note:** Local execution used isolated `127.0.0.1` Uvicorn processes with SQLite WAL + `REDIS_URL=memory://` (and an unbound TCP port for Redis outage injection). Multi-container PostgreSQL 16, Redis 7, PgBouncer, and Nginx failure tests are explicitly labeled **`BLOCKED`**.

---

## 1. Fault-Injection & Reliability Matrix

| Scenario | Execution Method | Measured Result | Status |
|---|---|---|---|
| Outbox hard-kill crash recovery | `500` HTTP `307`s accepted (`worker=false`) → `proc.kill()` → fresh OS subprocess `flush_all()` | `accepted=500`, `pending_after_kill=500`, `clicks_after_kill=0`, `flushed=500`, `clicks=500`, `raw=500`, `pending=0` | **PASS** |
| Graceful shutdown drain (`memory`) | Enqueue `150` events → `await analytics_buffer.stop()` | `accepted=150`, `flushed=150`, `in_flight_after_stop=0`, `clicks=150`, `raw=150` | **PASS** |
| Mid-flush reconciliation accounting | `asyncio.Event` barrier inside `persist_events_idempotently` (`test_memory_reconciliation_tracks_in_flight_batch`) | `in_flight_count=1`, `pending_count=1`, `unexplained_loss=0`, `balanced=True` | **PASS** |
| Redis TCP unavailable (real dead socket) | Point `REDIS_CACHE_URL` at unbound `127.0.0.1` port (`threshold=2`) | `/health/live=200`, `/health/ready=503` (`redis_cache=error`), `5/5` redirects `307` (fail-open), CB state **`open`** | **PASS** |
| Cold-cache stampede (`100/250/500/1,000`) | Synchronized TCP barrier, `CACHE_PREWARM_LIMIT=0`, fresh keys | Exact **`1` DB `SELECT`** at every tier, `0%` errors, all `307` + valid `Location` | **PASS** |
| Expired (`410`), missing (`404`), cold (`307`) Locust | `edge_cases_c50` (`50` users, `15 s`) | **`PASS`**, `0.0%` fail, `383.36 RPS`, `p95=41.0 ms`, `{'307':1657, '404':2183, '410':1647}` | **PASS** |
| Duplicate outbox `event_id` idempotency | `test_outbox_core_insert_deduplicates_and_persists` | `2` inserts of identical `event_id` → **`1` DB row** | **PASS** |
| Rate-limit atomicity & isolation | `400` concurrent reqs on `limit=200` key + follow-up `50` on `read` key | Exact `200:200, 429:200`; `read` key `50/50` HTTP `200` | **PASS** |
| Invalid auth & scope denial | `50` bad keys + `20` `links:read` POSTs + revoked/expired key Core tests | Exact `401:50`, `403:20`; revoked/expired keys return `401` | **PASS** |
| Strict real-infra startup guard | `test_strict_infra_mode_blocks_sqlite_and_memory_redis` | Rejects SQLite & `memory://` when `STRICT_INFRA_MODE=true` | **PASS** |
| Duplicate short codes under write concurrency | `600` single creates (`c=10/50/100`) + `2,000` bulk creates (`c=1/5/10`) | **`0`** duplicate codes, **`0`** HTTP errors | **PASS** |
| Cache invalidation / fencing & malformed Stream payload | `pytest` (`test_cache_and_failure_injection.py`) | Passed inside `85/85` suite | **PASS** (emulated) |
| Emergency auto-stop on latency breach | Locust `mixed_c250` baseline (`p95 > 2,500 ms`) | Watchdog halted run cleanly, wrote reports, deleted `450/450` test-owned links | **PASS** |
| PostgreSQL 16 restart / failover | Requires live PG16 container | Not executed on this host | **BLOCKED** |
| Real Redis 7 restart & AOF replay | Requires live Redis 7 container | Not executed on this host | **BLOCKED** |
| PgBouncer pool exhaustion behavior | Requires live PgBouncer container | Not executed on this host | **BLOCKED** |
| Nginx upstream failure / retry handling | Requires live Nginx + 2 API replicas | Not executed on this host | **BLOCKED** |

---

## 2. Key Reliability Defect Discovered & Fixed in This Pass

1. **In-flight batch accounting gap (`analytics_service.py`):** In `cde_results.json` (`71` events) and `stability_memory_300s.json` (`13` events), polling `queue_depth == 0` right after `queue.get()` popped the final batch made `reconciliation()` transiently show `accepted - flushed > 0` while `_persist_memory_batch()` was still committing. Fixed by tracking `self._in_flight_count` around `_persist_memory_batch()` and counting it inside `reconciliation()["pending_count"]` (verified deterministically with an `asyncio.Event` barrier).
2. **Locust `edge_cases` duplicate class registration (`locustfile.py`):** Loop variable `_cls` stayed bound to the last `_WORKLOAD_MAP` entry (`EdgeCaseRedirectUser`), causing Locust to discover it twice. Fixed with `del _wname, _cls` and verified with `edge_cases_c50` (`PASS`).
3. **Silent dev-backend fallback risk:** Added `STRICT_INFRA_MODE=true` (enabled in `docker-compose.yml`) so real-infrastructure benchmarks fail fast instead of silently using SQLite or `memory://`.

---

## 3. Edge-Case Locust HTML Evidence

- [edge_cases_c50/report.html](loadtest/locust/reports/capacity/edge_cases_c50/2026-12-25_043431_local_custom/report.html) (`307: 1,657`, `404: 2,183`, `410: 1,647`, `0.0%` failures, `p95 = 41.0 ms`)
