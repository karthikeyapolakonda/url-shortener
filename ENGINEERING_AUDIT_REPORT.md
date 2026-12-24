# Engineering Audit Report

**Repository:** `C:\Users\karth\.gemini\antigravity\scratch\url-shortener-main`  
**Git baseline:** `main` @ `8cae2cb` (prior baseline before this audit)  
**Audit date:** 2026-12-24  
**Host environment:** Windows 11 Home Build `26300`, ARM64 (`Snapdragon(R) X - X126100`, 8 logical cores, `15.61 GB` RAM), Python `3.12.10`.  
**Missing local infrastructure:** `docker`, `wsl`, `psql`, `postgres`, `redis-server`, `pgbouncer`, `nginx`, `k6`, `locust` are not installed. Live Render / Neon / Upstash deployments were **never** targeted for load testing.

---

## 1. Existing Architecture

The application is a modular-monolith URL shortening platform ("Stub", API v`3.0.0`):

- **FastAPI + pure-ASGI middleware stack** (`backend/app/main.py`): `FastRedirectASGIMiddleware` (handles unprotected single-segment `GET /{short_code}` directly), `MetricsASGIMiddleware`, `RequestContextASGIMiddleware`, `SecurityHeadersASGIMiddleware`, `BodySizeLimitASGIMiddleware`, `CORSMiddleware`, and optional `TrustedHostMiddleware`.
- **Two-tier caching** (`backend/app/cache/link_cache.py`): bounded in-process L1 LRU+TTL cache (with sampled `move_to_end`), L2 Redis (`redis_cache_gateway`, JSON payloads, negative caching), Redis Pub/Sub cross-replica L1 eviction (`url:v1:invalidate`), and per-key `asyncio.Future` singleflight coalescing.
- **Database layer** (`backend/app/db/session.py`, `backend/app/models/url.py`): SQLAlchemy `2.1.10` async engine (`asyncpg 0.32.0` / `aiosqlite 0.22.1`), optional read-replica engine, PgBouncer transaction-pooling compatibility (`statement_cache_size=0`, `prepared_statement_cache_size=0`, randomized `prepared_statement_name_func`, `NullPool`), Alembic (`20261221_0004 (head)`).
- **Analytics pipeline** (`backend/app/services/analytics_service.py`): supports `streams` (Redis Streams + consumer groups + `XAUTOCLAIM` + DLQ), `outbox` (durable DB table with PG `FOR UPDATE SKIP LOCKED` + exponential idle backoff + local wake), and `memory` (bounded queue with adaptive batching). Deduplication uses `UNIQUE(event_id)` + parameterized multi-row `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING event_id`.
- **Auth & security** (`backend/app/services/auth_service.py`, `backend/app/api/dependencies/auth.py`): Argon2id (`pwdlib`), JWT access + refresh tokens with SHA-256 hashed DB storage and atomic conditional rotation, Redis JTI revocation blacklist, password-reset & email-verification tokens, API keys with SHA-256 hashing and `last_used_at` touch throttling, RBAC (`admin`), custom domains, abuse reporting, and atomic Lua Redis rate limiting.
- **Infrastructure templates** (`docker-compose.yml`, `nginx/`, `pgbouncer/`, `monitoring/`): 15-service Compose stack with PostgreSQL 16, PgBouncer (`edoburu/pgbouncer:1.22.1-p0`), separate `redis-cache` (`allkeys-lru`) and `redis-streams` (`noeviction` + AOF `everysec`), one-shot `migrate` service, Nginx, exporters, Prometheus, and Grafana.

---

## 2. Defects Identified & Fixed in This Audit

| ID | Severity | Area | Root Cause | Fix Applied | Evidence |
|---|---|---|---|---|---|
| AUD-01 | **P0** | Cache consistency (`link_cache.py`, `redis_client.py`) | `resolve_link_singleflight` and L2→L1 fill wrote cache entries unconditionally even if a delete/update/invalidation happened mid-`await`, allowing stale/deleted link resurrection for up to 3,600 s in Redis and 60 s in L1. | Added bounded per-key local invalidation epoch table (`_l1_epochs` + `_l1_epoch_floor`), stale-future eviction in `_inflight_lookups`, atomic Redis delete+fence pipeline (`url:v1:fence:{code}`, 15 s TTL), and `_SET_IF_UNFENCED_LUA` script for cold L2 fills. | `test_stale_cache_resurrection_fenced_on_delete_and_l2_fill` PASSED |
| AUD-02 | **P0** | Cache consistency (`url_service.py`) | `update_link()` called `invalidate_link_cache()` then `cache_link(updated)` — concurrent update + delete could resurrect the older URL. | Switched `update_link()` to pure delete-on-write invalidation (removed trailing `cache_link`). | `test_stale_cache_resurrection_fenced_on_delete_and_l2_fill` PASSED |
| AUD-03 | **P0** | Analytics durability (`analytics_service.py`) | In `process_streams_once()`, messages missing `"payload"` were silently `XACK`ed without DLQ recording. | Missing-payload entries now call `record_dead_letter()` and increment `_dead_lettered_total` before `XACK`. | `test_streams_missing_payload_dlq_and_partial_retry_accounting` PASSED |
| AUD-04 | **P0** | Analytics accounting (`analytics_service.py`) | Retry exhaustion called `self._decrement_pending(events[:len(to_ack_dlq)])` — wrong slice when only later events in a batch exhausted retries. | Tracked `dlq_events` explicitly and passed only exhausted events to `_decrement_pending()`. | `test_streams_missing_payload_dlq_and_partial_retry_accounting` PASSED |
| AUD-05 | **P0** | PostgreSQL pool deadlock / atomicity (`analytics_service.py`) | On PostgreSQL outbox path (`lock_db is not None` holding `FOR UPDATE SKIP LOCKED`), `persist_events_idempotently()` opened a **second** DB connection from the same pool, risking pool deadlock and non-atomic outbox commit. | Added optional `session` + `auto_commit=False` (with `begin_nested()` savepoints on `IntegrityError`). PostgreSQL outbox processing now commits click inserts, rollups, counters, and `status='processed'` in **one** atomic transaction, with `lock_db.rollback()` before retry-metadata updates on failure. | `test_outbox_malformed_row_crash_restart_and_retention` PASSED (PG live deadlock test BLOCKED) |
| AUD-06 | **P1** | Security / Rate-limit bypass (`rate_limiter.py`, `fast_redirect.py`, `config.py`) | `nginx/nginx.conf` appends `$proxy_add_x_forwarded_for` on the right, yet both `rate_limiter.py` and `fast_redirect.py` read `parts[0]` (leftmost client-controlled header), allowing trivial IP spoofing bypass. | Added `TRUSTED_PROXY_HOPS` (default `1`) and shared `extract_client_ip()` selecting `parts[-hops]`. | `test_xff_rightmost_trusted_hop_blocks_rate_limit_spoofing` PASSED |
| AUD-07 | **P1** | Security / Header & JSON injection (`fast_redirect.py`, `asgi.py`) | Untrusted `X-Request-Id` was reflected into response headers, logs, and raw f-string JSON in `fast_redirect.py`'s `429` body. | Added shared `sanitize_request_id()` enforcing `^[A-Za-z0-9._:-]{1,64}$`. | `test_request_id_sanitization_prevents_json_and_header_injection` PASSED |
| AUD-08 | **P1** | Security / Auth bypass (`url_service.py`, `redirect.py`) | `verify_link_password()` never checked `expires_at` (`POST /{code}/unlock` unlocked expired links indefinitely), and `GET /{code}?password=` used the `redirect` limit (`120/min`) instead of `login` (`5/min`). | Added `verify_link_password_status()` returning `"expired"` → `410 Gone` on both paths, and enforced `rate_limiter.check("login", request)` for `GET ?password=`. | `test_password_protected_link_expiration_and_login_rate_limit` PASSED |
| AUD-09 | **P1** | Security / Missing rate limits (`auth.py`, `domains.py`) | `password-reset/confirm`, `verify-email/confirm`, and `domains/{id}/verify` lacked rate limits. | Added `rate_limiter.check("login", request)` on all three endpoints. | `test_confirm_and_domain_verify_endpoints_rate_limited` PASSED |
| AUD-10 | **P1** | Security / Broken access control (`dependencies/auth.py`, `links.py`, `analytics.py`, `auth.py`) | `api_key_scopes` was parsed onto `request.state` but **never enforced**; `api_keys.rate_limit_per_minute` was **never enforced**; a read-only API key could mint new full-scope API keys via `POST /api/auth/api-keys`. | Added atomic Redis per-key rate limiting inside `get_current_user`, `enforce_api_key_scope()` on link & analytics routes (`links:read`, `links:write`, `analytics:read`), and `require_bearer_jwt()` on API-key CRUD & email-verification request routes. | `test_api_key_scope_enforcement_rate_limit_and_no_escalation` PASSED |
| AUD-11 | **P1** | Security / URL validation (`privacy.py`) | `detect_suspicious_url()` did not block backslash authority open-redirect tricks (`https://good.com\@evil.com`) or `169.254.170.2`, `fd00:ec2::254`, `metadata.azure.com`. | Added backslash authority regex and additional cloud metadata host checks. | `test_suspicious_url_blocks_backslash_and_cloud_metadata_hosts` PASSED |

---

## 3. Concurrency & Performance Bottlenecks Observed

- **Single-worker CPU saturation:** In the 3-trial localhost sweep, one Uvicorn worker saturated ~`92–104%` of one Oryon core around **`4,307–5,015` median RPS** for hot L1 redirects; scaling past ~5K RPS requires multiple Uvicorn workers behind Nginx (`WEB_CONCURRENCY=4` in `docker-compose.yml`).
- **In-memory analytics RSS growth:** Under `ANALYTICS_BACKEND=memory`, worker `PID 11004` RSS climbed from **`133.0 MB`** → **`383.7 MB`** across heavy burst trials as queued `PendingClickEvent` objects + live socket buffers + pymalloc arenas accumulated. Production should run `ANALYTICS_BACKEND=streams` (or `outbox`) with `ANALYTICS_WORKER_IN_PROCESS=false` so API workers stay lean.
- **Cold-key SQLite serialization:** `500` distinct cold keys hit **`512.0 RPS`** (`p95 = 922.17 ms`) on single-worker SQLite WAL; real PostgreSQL 16 + connection pool concurrency remains **BLOCKED** locally.
- **Cross-region Render ↔ Neon latency (observed in user logs):** `SELECT 1` took **`177.61 ms`** between Render (Oregon) and Neon, explaining all prior `database.slow_query` warnings (`DB_SLOW_QUERY_MS=100`). Prior commit `8cae2cb` added exponential idle backoff (`200 ms → 5 s`) + local `_outbox_wake` event.

---

## 4. Remaining Risks & Limitations

1. **No live Docker / PostgreSQL 16 / real Redis 7 execution** on this Windows ARM64 host (`docker`, `wsl`, `psql`, `redis-server` missing). All `FOR UPDATE SKIP LOCKED`, `EXPLAIN ANALYZE`, `pgbouncer` transaction-pooling, Redis 7 AOF restart, and multi-process Redis Lua rate-limit tests remain **BLOCKED**.
2. **In-process singleflight scope:** `_inflight_lookups` coalesces misses *per worker process*, not across multiple workers/replicas (so `N` replicas can still send up to `N` DB queries on a cold miss).
3. **Fail-open Redis dependencies:** When Redis is unreachable, rate limiting and JWT access-token JTI revocation fail open (availability over strict enforcement). Documented in `SECURITY_AUDIT_REPORT.md`.
4. **Domain verification token in query parameter:** `POST /api/domains/{id}/verify?token=...` passes the token in the URL query string (could appear in proxy logs). Kept for backward compatibility; should migrate to request body in v4.
5. **Cross-replica `url:v1:fence:` TTL window:** Redis invalidation fence lasts `15 s`; a DB lookup stalled longer than `15 s` could theoretically write a stale entry (mitigated by `db_command_timeout_seconds=15.0`).
6. **Chunked body size limit:** `BodySizeLimitASGIMiddleware` inspects `Content-Length` only; chunked streaming uploads require edge enforcement (Nginx `client_max_body_size 1m`).
7. **Live Upstash token rotation:** Earlier in the session the user pasted their Upstash token into chat; it was not saved to any repo file, but manual rotation in Upstash Console is still recommended.
