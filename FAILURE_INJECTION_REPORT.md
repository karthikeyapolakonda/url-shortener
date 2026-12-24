# Failure Injection & Recovery Report

**Delivery semantics contract:** Analytics uses **at-least-once delivery with idempotent database persistence** (`event_id` uniqueness + parameterized `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING event_id`). We do **not** claim distributed exactly-once delivery.

---

## 1. Executed Failure-Injection Scenarios

| # | Scenario | How Reproduced (Deterministic) | Expected Behavior | Actual Result | Status |
|---|---|---|---|---|---|
| FI-01 | **Events accepted, server hard-killed before flush** (`outbox`) | `run_principal_bench.py`: Uvicorn started with `ANALYTICS_BACKEND=outbox`, `ANALYTICS_WORKER_IN_PROCESS=false`; `500` HTTP `307` redirects accepted; **`proc.kill()`** (`TerminateProcess`); new Python subprocess ran `analytics_buffer.flush_all()`. | `500` rows durable in `analytics_outbox`, `0` clicks lost across OS process kill, `500` clicks + `500` raw events after recovery. | `accepted_307=500`, `pending_after_hard_kill=500`, `clicks_after_hard_kill=0`, `flushed_by_new_process=500`, `clicks_after_recovery=500`, `raw_events_after_recovery=500`, `pending_after_recovery=0`, `zero_loss_verified=true`. | **PASSED** (SQLite WAL) |
| FI-02 | **Worker crash after DB commit, before Redis `XACK`** | `test_streams_crash_after_db_commit_before_xack_is_idempotent`: patched `redis_streams_gateway.xack` to raise `RuntimeError("worker killed")` after DB commit; second pass ran `process_streams_once(reclaim_idle_ms=0)` via `XAUTOCLAIM`. | All 10 messages stay in PEL, replay is idempotent, `links.clicks == 10` and `COUNT(click_events) == 10` (no double count). | Exact match: `PEL 10 → 0`, `clicks == 10`, `ev_cnt == 10`. | **PASSED** (`InMemoryRedis`) |
| FI-03 | **Missing `payload` field in Stream message** | `test_streams_missing_payload_dlq_and_partial_retry_accounting`: `XADD` without `"payload"` field. | Move to `AnalyticsDeadLetter`, increment `_dead_lettered_total`, then `XACK` (no silent drop). | `dlq.last_error == "Missing stream payload"`, `PEL == 0`. *(Fixed AUD-03)* | **PASSED** (`InMemoryRedis`) |
| FI-04 | **Partial batch retry exhaustion** (`streams`) | Batch `[A, B]` with `B` at retry `1/2`, `A` at `0/2`; `persist_events_idempotently` mocked to raise `RuntimeError("db down")`. | Only `B` moves to DLQ and decrements `pending_clicks("B")`; `A` stays pending with retry count `1`. | `pending("B") == 0`, `pending("A") == 1`, `retries[A] == 1`, `B` removed. *(Fixed AUD-04)* | **PASSED** (`InMemoryRedis`) |
| FI-05 | **Malformed JSON payload in `analytics_outbox`** | `test_outbox_malformed_row_crash_restart_and_retention`: injected `"{not-valid-json"` alongside 5 valid events, wiped in-memory buffer (`reset_for_tests()`), ran `flush_all()`. | Malformed row dead-lettered; all 5 valid events persisted; no poison-pill loop blocking batch. | `flushed == 5`, `clicks == 5`, DLQ row present. | **PASSED** (SQLite WAL) |
| FI-06 | **Outbox retention cleanup safety** | Inserted old `pending` row (`created_at` 5 days ago), ran `cleanup_processed_outbox()`. | Only `status == "processed"` rows deleted; `pending` rows preserved. | `old-pending-keep` retained intact. | **PASSED** (SQLite WAL) |
| FI-07 | **DB failure during cold singleflight resolution** | `test_singleflight_db_failure_and_redis_outage_behavior`: 50 concurrent waiters on failing `loader()`. | All 50 waiters receive exception cleanly, no negative cache poisoned, `_inflight_lookups` emptied. | All 50 raised `RuntimeError`, cache empty, `active_inflight == 0`. | **PASSED** |
| FI-08 | **Redis failure during cache population** | Patched `set_if_unfenced` to raise `ConnectionError("redis down")` during cold lookup. | L1 still populated, caller still receives redirect target. | Redirect served, L1 hit on follow-up. | **PASSED** |
| FI-09 | **Cache invalidation racing cold singleflight DB lookup** | `asyncio.Event` paused `loader()`, `invalidate_link_cache()` executed mid-flight, then `loader()` returned old row. | Neither L1 nor L2 populated with stale entry; Redis fence key set; subsequent cross-replica `if_unfenced=True` write rejected. | `fenced_stale_skips += 1`, L1 miss, L2 `None`, fence key exists, stale L2 fill rejected. *(Fixed AUD-01)* | **PASSED** |
| FI-10 | **L2→L1 fill racing local eviction** | Patched L2 `get()` to invoke `evict_local_l1()` mid-await. | L1 must not retain stale value after L2 read completes. | Verified L1 empty after deleting L2. *(Fixed AUD-01)* | **PASSED** |
| FI-11 | **Streams outage fallback to outbox** | `test_redis_cache_and_streams_gateways_isolated`: patched `redis_streams_gateway.xadd` to raise `ConnectionError`. | In `durable` policy, event falls back to `analytics_outbox` without loss. | Event present in `analytics_outbox`. | **PASSED** |
| FI-12 | **Concurrent refresh-token & password-reset replay** | `test_concurrent_refresh_rotation_and_password_reset`: `asyncio.gather` double-submit of identical refresh token and identical reset token. | Refresh: exactly one `200` + one `401`, reuse detection revokes sibling token. Reset: exactly one `200` + one `400`. | `[200, 401]`, sibling revoked (`401`), reset `[200, 400]`. | **PASSED** (SQLite WAL) |
| FI-13 | **Outbox retry exhaustion → DLQ** | `test_outbox_retry_exhaustion_moves_event_to_dlq`: mocked `RuntimeError("simulated pg outage")` across `max_retries=2`. | Row transitions to `dead_lettered`, inserted in `analytics_dead_letters`, `balanced=True`. | `dlq_cnt=1`, `outbox_status="dead_lettered"`, `balanced=True`. | **PASSED** (SQLite WAL) |
| FI-14 | **Redis restart with AOF persistence** | Requires live Redis 7 container (`--appendonly yes --appendfsync everysec`). | Streams & consumer groups survive container restart. | Not executed — `docker`/`redis-server` unavailable. | **BLOCKED** |
| FI-15 | **PostgreSQL restart / `FOR UPDATE SKIP LOCKED` multi-worker** | Requires live PostgreSQL 16 container. | Disjoint batches claimed across workers; deadlocks avoided via shared `lock_db` session. | Code fix applied (AUD-05) & `session` reuse verified on SQLite; live PG contention not executed. | **BLOCKED** |
| FI-16 | **Multi-process Redis 7 Lua rate-limiting & network drop** | Requires live Redis 7 + multiple Uvicorn processes. | Shared counter strictly enforces limit across processes; fail-open metric increments on outage. | Single-process HTTP test (`500`×`307`, `500`×`429`) PASSED; multi-process Redis 7 not executed. | **BLOCKED** |

---

## 2. Reconciliation Equation (Hard-Kill Test FI-01)

$$\text{Accepted (500)} = \text{Persisted (500)} + \text{Pending (0)} + \text{Rejected (0)} + \text{DLQ (0)} + \text{Dropped (0)} + \text{Unaccounted (0)}$$

---

## 3. Remaining Failure-Mode Weaknesses

1. **Simulated vs real Redis Streams:** FI-02, FI-03, FI-04, FI-11 used `InMemoryRedis`; real Redis 7 AOF crash behavior (including `everysec` ≤1 s loss window on hard OS power loss) is documented but untested live.
2. **PostgreSQL aborted-transaction rollback on failure:** AUD-05 added `await lock_db.rollback()` before `_record_retries(lock_db)` on exceptions; must be smoke-tested against real PostgreSQL 16 once Docker is available.
3. **In-memory `analytics_backend=memory` is NOT crash-safe:** Any event accepted in `memory` mode is lost on `SIGKILL` / OOM; only `outbox` and `streams` provide durability.
4. **DLQ write failure under prolonged DB outage:** If `record_dead_letter` raises during retry exhaustion, AUD-05 logs `analytics.dlq_write_failed` and leaves the outbox row `pending` so it is not silently lost (at-least-once safe), though it will retry again on the next cycle.
