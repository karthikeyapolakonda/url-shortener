# Technical Interview Preparation Guide — Stub URL Shortener (`90` Q&As)

Grounded strictly in the actual repository code and verified measurements (`86` backend tests / `87.46%` coverage; local benchmarks on `SQLite WAL + memory://`, PG16/Redis 7 live runs currently `BLOCKED`).

---

## Project Pitches

### 2-Minute Elevator Pitch
"I built **Stub**, an asynchronous Python/FastAPI URL shortener focused on concurrency correctness, crash-safe analytics, and honest performance engineering. On the read path, a pure-ASGI middleware bypasses FastAPI routing overhead (~43 Python calls/req on L1 hit), checks bounded L1 LRU+TTL → Redis L2 with Lua invalidation fencing, and collapses cold misses via per-key singleflight so 1,000 synchronized requests trigger **1** DB `SELECT`. On the write/analytics path, I separated Redis cache (`allkeys-lru`) from durable Redis Streams (`noeviction` + AOF `everysec`) with a PostgreSQL transactional outbox fallback and atomic `ON CONFLICT DO NOTHING RETURNING` deduplication. Using `cProfile`, `EXPLAIN QUERY PLAN`, and a fail-closed Locust suite, I caught a `5.3×` load-generator CPU ceiling, raised durable outbox writes **`2.91×`** (`197.7 → 575.7/s` at `c=250`), improved mixed Locust throughput **`+210.5%`** (`183.5 → 569.8 RPS`), and caught/fixed a stranded-outbox fallback bug during Streams outages. All local numbers are honestly labeled SQLite WAL + `memory://`, with a turnkey Docker Compose + PG16/Redis 7 validation suite ready."

### 5-Minute Architecture Walkthrough
1. **Layering & dual API prefix:** `main.py` mounts `/api/*` and `/api/v1/*`, keeping routes thin (`api → services → repositories → db/cache`).
2. **Hot redirect fast path:** `FastRedirectASGIMiddleware` handles unprotected `GET /{short_code}`, applies rightmost-XFF IP extraction + atomic Lua rate limiting (fail-open on Redis loss), serves L1/L2/singleflight Core `SELECT`, and emits salted-hash click events.
3. **Invalidation & resurrection prevention:** Updates/deletes bump local `_l1_epochs`, run Lua `delete_and_fence` (15 s TTL), and broadcast Pub/Sub evictions; cold fills call `set_if_unfenced` so slow lookups never resurrect deleted URLs.
4. **Durability & failure isolation:** `streams` mode (`XREADGROUP`/`XAUTOCLAIM`/DLQ) falls back to `analytics_outbox` on `RedisUnavailableError`; Phase 12 added `drain_outbox_fallback_once()` so both standalone workers and in-process loops drain fallback rows automatically using `FOR UPDATE SKIP LOCKED`.
5. **Security & observability:** Argon2id, refresh reuse-attack revocation, instant `X-API-Key` revocation, sanitized request IDs, `STRICT_INFRA_MODE=true`, multiprocess Prometheus, 5 Grafana dashboards, and fail-closed Locust guardrails.
6. **Trade-offs & honest gaps:** Breakdown cache trades 10 s staleness for `>200×` faster repeat reads (currently per-process). `X-API-Key` trades an extra DB checkout for instant revocation. Live PG16/Redis 7/PgBouncer/Nginx runs remain `BLOCKED` locally without WSL2/Docker and are queued via `run_real_infra_validation.sh` and GitHub Actions.

---

## Key Engineering Trade-Offs

| Decision | Benefit | Cost / Trade-Off |
|---|---|---|
| Pure-ASGI fast redirect | ~944 → ~43 calls/req | Duplicates 404/410 HTML bytes; skips `?password=` & `country` header |
| Per-key `10 s` breakdown cache | `mixed_c250` `+210.5%`, `p50` `6,400→27 ms` | Up to 10 s stale; per-process until moved to Redis L2 |
| Uncached `X-API-Key` Core JOIN | 100% instant revocation | 2 DB checkouts/req (`95–143 RPS` locally) |
| Fail-open Redis RL/cache | Redirects stay `307` during cache outage | Brief rate-limit relaxation when Redis dies |
| `NullPool` + `statement_cache_size=0` | Safe PgBouncer transaction pooling | Slightly more client-side parse overhead per query |
| Core `INSERT` in `engine.begin()` | `2.91×` faster outbox writes | Slightly lower-level than ORM `session.add()` |

---

## Section A — 30 Backend Engineering Questions

1. **Why FastAPI over Flask/Django for this service?** Native `async`/`await` ASGI matches I/O-bound cache/DB/Streams fan-out and Pydantic v2 validates inputs fast; pure-ASGI middleware lets us bypass FastAPI DI on hot redirects.
2. **Explain the layered architecture in Stub.** `routes` parse HTTP/auth/scopes, `services` enforce business rules & caching, `repositories` own SQL, and `db`/`cache` encapsulate engine/Redis gateways.
3. **Why mount both `/api/*` and `/api/v1/*`?** Preserves backward compatibility with the existing Next.js frontend and clients while enabling non-breaking versioned API evolution.
4. **Why bypass FastAPI routing with `FastRedirectASGIMiddleware`?** Profiling showed routing + dependency solving burned ~85% of CPU (~944 calls/req). Bypassing it for unprotected `GET /{short_code}` cut overhead to ~43 calls/req.
5. **How are password-protected links handled safely?** Fast redirect skips `?password=` and links with `has_password=True`, falling through to FastAPI + Argon2id verification rate-limited under the `login` bucket.
6. **How does `lifespan` handle graceful shutdown?** Stops `expiration_worker`, flushes `analytics_buffer`, stops Pub/Sub `invalidation_bus`, closes both Redis gateways, then disposes `read_engine` and `engine`.
7. **Why use `STRICT_INFRA_MODE=true` in Compose?** Prevents silent fallback to SQLite or `memory://` Redis in production-like environments by failing Pydantic `Settings` validation at startup.
8. **What is the difference between `/health/live` and `/health/ready`?** `/health/live` checks only process liveness (zero DB/Redis calls—ideal for UptimeRobot/Render keep-alive). `/health/ready` pings DB, read replica, `redis_cache`, `redis_streams`, and workers, returning `503` when degraded.
9. **How does `extract_client_ip` prevent X-Forwarded-For spoofing?** When `TRUST_PROXY_HEADERS=true`, it reads the rightmost trusted proxy hop (`parts[-hops]`) appended by Nginx/Render instead of spoofable `parts[0]`.
10. **Why sanitize `X-Request-ID` with a regex?** Prevents CRLF/header reflection, log forging, and JSON injection inside fast-path `429` error responses (`^[A-Za-z0-9._:-]{1,64}$`).
11. **How does refresh-token rotation stop replay attacks?** Each refresh issues a new token pair and marks the old `jti` revoked. Replaying a rotated token returns `401` and revokes the user's token chain.
12. **How does `logout` invalidate access tokens before expiry?** Stores the access token's `jti` in the revocation store (checked on every JWT request in `get_current_user`).
13. **Why are API keys stored as SHA-256 hashes instead of plaintext?** High-entropy random keys (`stb_...`) resist brute force, so fast SHA-256 avoids Argon2 latency per API request while keeping DB leaks non-exploitable.
14. **How are API-key scopes enforced?** `enforce_api_key_scope(request, scope)` blocks `X-API-Key` requests missing `links:read`/`links:write`/`analytics:read` with `403`, while `require_bearer_jwt` blocks keys from managing keys/account settings.
15. **Why throttle `api_keys.last_used_at` updates?** Writing `UPDATE api_keys` on every read turns read traffic into write contention; throttling (`api_key_touch_interval_seconds`) keeps 1 UPDATE per interval.
16. **How does `Idempotency-Key` work on `POST /api/links`?** `UNIQUE(owner_id, idempotency_key)` prevents duplicate short links when clients retry timed-out requests.
17. **How does optimistic concurrency work on `PATCH /api/links/{code}`?** Clients pass `expected_version`; mismatches raise `ConflictError` (`409`), preventing lost updates.
18. **How is CSV export protected against formula injection?** `sanitize_csv_cell()` prefixes risky leading characters (`=`, `+`, `-`, `@`, etc.) before writing rows in `export_analytics_csv`.
19. **Why never crawl/fetch submitted destination URLs?** Fetching user URLs exposes the backend to SSRF attacks; Stub validates scheme/length/control chars/blocklist statically instead.
20. **How does Stub protect visitor privacy in analytics?** New `ClickEvent` writes store `ip_address=None` and persist only salted `ip_hash` (`hash_ip` with `ANALYTICS_IP_HASH_SALT`).
21. **Why sample access logs (`ACCESS_LOG_SAMPLE_RATE=0.01`)?** Logging every redirect at thousands of RPS burns CPU and disk I/O; errors (`>=400`) and slow requests are always logged at 100%.
22. **What is `PROMETHEUS_MULTIPROC_DIR`?** Aggregates Prometheus counters/gauges/histograms across Uvicorn worker processes on `/metrics`; startup clears stale `.db` files before spawning workers.
23. **Why scrape `api` via Compose DNS SD instead of Nginx?** Scraping Nginx hits only one random replica per scrape; `dns_sd_configs: names: ["api"]` collects metrics from **every** replica directly.
24. **How does `BodySizeLimitASGIMiddleware` work—and what gap exists?** Rejects `Content-Length > MAX_REQUEST_BODY_BYTES` with `413`. Audit gap `AUD-04`: chunked bodies without `Content-Length` rely on Nginx `client_max_body_size` unless `receive()` is wrapped.
25. **How does QR generation stay fast?** `render_qr_code` caches renders (LRU `qr_cache_max_size=1024`) and sets `Cache-Control: public, max-age=86400`.
26. **Why use `307 Temporary Redirect` instead of `301`?** Browsers permanently cache `301`, bypassing click analytics, link updates, password gates, and expiration checks. `307` preserves method and keeps clicks observable.
27. **How does custom-domain verification work?** Generates a `stub-verify=<token>` secret compared via `secrets.compare_digest` (constant-time). Production hardening adds live DNS TXT lookup.
28. **How is the background expiration worker safe across replicas?** Acquires a Redis distributed lock (released via compare-and-delete Lua script) before running batches and invalidating caches.
29. **Why is `analytics_dead_letters` needed?** Isolates poison-pill/malformed payloads after `analytics_max_retries` so one bad event cannot head-of-line block healthy analytics batches.
30. **Why keep `test_framework.py` fail-closed for production load tests?** `environment_guard.py` requires explicit `ALLOW_PRODUCTION_LOAD_TEST=true`, host allowlists, HTTPS, read-only `anonymous` mode, and caps prod smoke at `5` users / `1/s` / `60s`.

---

## Section B — 15 SQL / PostgreSQL Questions

31. **Why SQLAlchemy 2.0 `asyncpg` instead of `psycopg2`?** Non-blocking socket I/O fits FastAPI's event loop without exhausting thread pools under high concurrency.
32. **Why disable `statement_cache_size` & `prepared_statement_cache_size` with PgBouncer?** In `transaction` pool mode, backend PG connections are reassigned between clients; cached prepared statements collide with `DuplicatePreparedStatementError`.
33. **Why enable `NullPool` when `DB_USE_PGBOUNCER=true`?** Avoids double-pooling (SQLAlchemy pool on top of PgBouncer pool) and cuts idle memory across `2×4=8` workers.
34. **Check the pool budget math in `docker-compose.yml`.** PgBouncer `DEFAULT_POOL_SIZE=60 + RESERVE_POOL_SIZE=10 = 70 << postgres max_connections=200` (leaving headroom for migrations, superuser, and exporters).
35. **How does `normalize_asyncpg_url` handle Neon/Render DSNs?** Rewrites `postgres://` → `postgresql+asyncpg://`, strips `channel_binding`, and converts `sslmode=` → `ssl=` so `asyncpg.connect()` never crashes.
36. **Why use keyset pagination (`cursor`) over `OFFSET`?** Deep `OFFSET` scans and discards `N` rows (`O(N)`); keyset seeks directly on `ix_links_owner_created_at (owner_id, created_at)` (`O(log N)`).
37. **How does `include_total=false` speed up listings?** Skips the extra `COUNT(*)` query on large multi-tenant link tables.
38. **Why does `fetch_redirect_target_core` skip `AsyncSession`?** Cache misses only read 6 immutable columns; using Core `select()` via `read_engine.connect()` skips ORM session/identity-map hydration overhead.
39. **How does `bulk_create_links` stay `0.03` queries/link?** Runs 1 link count, 1 batched `blocked_domains IN (...)` check, and 1 multi-row `INSERT ... RETURNING` per 100-item batch (no N+1).
40. **How does `SELECT ... FOR UPDATE SKIP LOCKED` make outbox workers concurrent?** Two workers polling `analytics_outbox` claim disjoint pending rows without blocking each other; crashed transactions automatically release row locks.
41. **How does `ON CONFLICT DO NOTHING RETURNING event_id` prevent double-counting?** PostgreSQL atomically enforces `UNIQUE(event_id)` and returns **only** newly inserted IDs, so `links.clicks` and `click_rollups` increment strictly once even during concurrent replays.
42. **Why keep `click_rollups` (hourly buckets)?** Turns range time-series dashboard queries from scanning millions of raw `click_events` into reading O(hours) pre-aggregated rows.
43. **Why run `alembic upgrade head` in a one-shot `migrate` service?** Prevents race conditions from multiple API replicas migrating simultaneously; `service_completed_successfully` blocks API/worker startup if migration fails.
44. **What does `ix_links_is_active_expires_at` optimize?** Powers the periodic expiration sweep so only active expiring rows are scanned instead of the whole `links` table.
45. **Why is `EXPLAIN (ANALYZE, BUFFERS)` better than `EXPLAIN` alone?** `EXPLAIN` shows only planner estimates; `ANALYZE, BUFFERS` executes the query and exposes actual row counts, loops, shared buffer hits/reads, and temp spills.

---

## Section C — 15 Redis & Caching Questions

46. **Why deploy two separate Redis 7 instances?** `redis-cache` uses `allkeys-lru` (no disk) so hot caches stay bounded; `redis-streams` uses `noeviction` + AOF `everysec` so cache evictions can **never** drop durable click events.
47. **What does `delete_and_fence` + `set_if_unfenced` solve?** Prevents *stale cache resurrection*: if Request A reads old URL `v1` from DB while Request B deletes/updates to `v2`, Request B deletes the key and sets a 15 s Lua fence; Request A's `set_if_unfenced` sees the fence and refuses to write `v1`.
48. **Why do you ALSO need local `_l1_epochs`?** Redis Lua fencing protects L2, while `_l1_epochs` protects each worker's in-process L1 from concurrent stale writes during in-flight lookups.
49. **Why sample LRU promotion every 8th hit (`& 7 == 0`)?** Mutating `OrderedDict.move_to_end()` on every hot hit adds Python overhead; sampled promotion keeps hot keys near the tail with ~87% less churn.
50. **What is negative caching and why use short TTLs (`5s` L1 / `60s` L2)?** Caches `__MISSING__` for nonexistent/inactive codes to block DB flood attacks, with short TTLs so newly created codes appear quickly.
51. **Why must `REDIS_PUBSUB_SOCKET_TIMEOUT_SECONDS` (5s) exceed `REDIS_PUBSUB_POLL_TIMEOUT_SECONDS` (1s)?** Prevents idle polls from throwing spurious socket timeout/reconnect warnings every second.
52. **Explain the atomic Lua rate-limiter script.** Executes `INCR`, conditional `EXPIRE`, and `TTL` healing inside one Redis atomic command (1 RTT)—guaranteeing keys never live forever without a TTL on crash between `INCR` and `EXPIRE`.
53. **Why compare-and-delete Lua for lock release?** Prevents Worker A (whose lock expired mid-GC) from accidentally deleting Worker B's newly acquired lock.
54. **What happens when Redis cache dies?** Circuit breaker opens, `/health/ready` returns `503` (keeping `/health/live = 200`), rate limiting and cache lookups fail open to DB, and redirects continue returning `307`.
55. **Explain Redis Streams `XREADGROUP`, `XACK`, and `XAUTOCLAIM`.** `XREADGROUP` delivers events to one consumer in a group; `XACK` removes them from the PEL only *after* DB commit; `XAUTOCLAIM` lets healthy workers steal idle unacked entries from crashed consumers.
56. **Why does every analytics worker need a unique `ANALYTICS_CONSUMER_NAME`?** Duplicate names (e.g., PID 1 inside two containers) cause consumers to share PEL ownership and mis-route `XAUTOCLAIM` recovery.
57. **How does `process_streams_once` handle `NOGROUP` after a Redis restart?** Catches `"NOGROUP"`, clears cached `_ensured_groups`, recreates the consumer group, and retries `xreadgroup` cleanly.
58. **Why skip JSON serialization only when `redis_cache_gateway.is_memory` is True?** Real Redis stores JSON strings across processes; skipping JSON in `memory://` avoids pointless CPU only in the in-process fallback.
59. **Why is AOF `appendfsync everysec` a practical durability trade-off?** Limits crash window to ~1 s of acknowledged stream writes without paying per-`fsync` latency on every `XADD`.
60. **When is `memory://` acceptable vs forbidden?** Acceptable for local unit tests and offline dev; forbidden by `STRICT_INFRA_MODE=true` and `validate_real_infra.py` for real-infra validation.

---

## Section D — 10 Concurrency Questions

61. **How does singleflight coalescing work?** First caller creates an `asyncio.Future` in `_inflight_lookups[code]` and runs `loader()`. Waiters hit the existing future via `await asyncio.shield(fut)`.
62. **Why wrap coalesced waiters in `asyncio.shield()`?** If one client disconnects and cancels its waiter task, the shared leader future stays alive for all other waiters.
63. **Why unblock singleflight waiters after L1 fill rather than after L2 Redis `SET`?** Prevents a slow L2 write from stalling 499 waiting tasks that can immediately read the value from L1.
64. **What happens if `loader()` raises an exception?** `future.set_exception(exc)` propagates cleanly to waiters and `finally` removes the future so keys never deadlock in `_inflight_lookups`.
65. **How did you prove `1` DB `SELECT` under 1,000-way stampede?** Flushed L1/L2, set `CACHE_PREWARM_LIMIT=0`, created a fresh short code, synchronized 100/250/500/1,000 TCP clients behind a start barrier, and instrumented DB `SELECT` counts (`1` at every tier).
66. **How is short-code generation concurrency-safe without pre-checking existence?** Generates CSPRNG Base62 codes and relies on the DB `UNIQUE` constraint, retrying on `IntegrityError`—zero TOCTOU race or extra `SELECT`.
67. **Why run Argon2id hashing off the asyncio event loop?** Argon2id is intentionally CPU/memory-heavy; running it synchronously would stall every concurrent redirect on that worker loop.
68. **How does `drain_outbox_fallback_once` avoid concurrent double-processing?** Uses PostgreSQL `FOR UPDATE SKIP LOCKED` plus `UNIQUE(event_id)` atomic `INSERT ... ON CONFLICT DO NOTHING RETURNING`.
69. **Why do distributed Locust workers skip `_on_quitting()` report writes?** Prevents N workers from clobbering the master's CSV/HTML reports and running duplicate link cleanups; `MasterRunner` syncs `stats.total` instead.
70. **Why can Windows `uvicorn --workers > 1` behave differently from Linux?** Windows `SelectorEventLoop` caps FD/sockets (~512/worker) and lacks `epoll`/`SO_REUSEPORT`, unlike Linux containers.

---

## Section E — 10 System Design Questions

71. **How would you scale Stub to 100K redirect RPS?** Multi-region stateless FastAPI/edge workers behind GeoDNS + CDN/edge KV cache for top 1% hot links, read replicas + PgBouncer, partitioned `click_events` / OLAP (ClickHouse), and Kafka/Redpanda replacing single-node Redis Streams.
72. **How do you handle celebrity/hotkey skew (Zipf traffic)?** L1 in-process cache absorbs hot keys with zero Redis RTT; singleflight prevents miss stampedes; for huge fan-out, add jittered TTLs and edge caching.
73. **What database partitioning strategy fits `click_events` at 1B+ rows?** Monthly range partitioning on `occurred_at` (instant old-partition drops, smaller indexes), keeping hourly `click_rollups` hot for dashboards.
74. **How would you guarantee zero data loss across an entire Redis region failure?** Synchronous PostgreSQL outbox fallback (already built + Phase 12 fix!) or multi-AZ Kafka/MSK with `acks=all`, `min.insync.replicas=2`.
75. **When would you switch from random Base62 to range-allocated IDs (ZooKeeper/Redis Hi-Lo)?** Random 7-char Base62 ($62^7 \approx 3.52 \times 10^{12}$) suffices past tens of millions of links with low collision rate; range-allocated counters eliminate retries at billions of writes/day.
76. **How would you share `AnalyticsService.get_breakdown()` cache across replicas?** Move the `OrderedDict` LRU+TTL cache to `redis-cache` keyed by `(owner_id, short_code, start, end, limit)` with short TTL (10–30 s).
77. **How would you protect against abusive URL creation floods?** Layered limits: Nginx edge `limit_req`, Redis Lua per-IP & per-user quotas, `max_links` DB quota, CAPTCHA/email verification for untrusted accounts, domain blocklists.
78. **How would you deploy zero-downtime schema migrations?** Expand-and-contract (additive nullable column → backfill → switch code → drop legacy column), never blocking `ALTER TABLE` locks on hot tables.
79. **How would you design multi-tenant custom domains securely?** Require DNS TXT ownership proof (`dnspython` check), automated ACME TLS termination at edge, `UNIQUE(domain)`, and host-header routing with tenant isolation.
80. **Where should rate limiting sit: Nginx, Redis, or both?** Both—Nginx `limit_req` drops volumetric floods cheaply before Python; Redis Lua enforces distributed per-user/per-API-key business quotas across replicas.

---

## Section F — 10 Performance Engineering Questions

81. **How did you discover Locust was the bottleneck?** Measured *both* PIDs via `psutil`: Locust hit `85–91%` CPU at `1,788.5 RPS` while Uvicorn sat at `39–42%`. Switching to raw `asyncio` TCP exposed `9,467.6 RPS` (`5.29×` higher).
82. **What is the difference between virtual users, concurrent TCP connections, and RPS?** Virtual users sleep between requests (think time); concurrent TCP connections stay open simultaneously; RPS is completed responses per second ($N \approx \text{RPS} \times L$, Little's Law).
83. **Why track `p50`/`p95`/`p99` instead of average latency?** Averages hide tail spikes (e.g., `mixed_c100` redirect avg was `72.9 ms` while `breakdown` `p95` was `7,600 ms`).
84. **Why did `mixed_c250` auto-stop before Exp 2?** Six uncached `JOIN`+`GROUP BY` scans per `breakdown` call on `106K` rows saturated `260–286%` CPU, pushing `p95` past the `2,500 ms` emergency stop threshold.
85. **Why choose TTL+singleflight over optimizing Python aggregation first?** Micro-benchmarking proved streaming `Counter` only saved `1.38×`; singleflight+TTL cut `p50` `6,400 → 27 ms` (`-99.6%`) and lifted `mixed_c250` `+210.5%`.
86. **What did `cProfile` reveal in the durable outbox path?** `2,011.1` Python calls/req (`603,336` / 300 events), ~73% in SQLAlchemy ORM `state_changes._go` / `greenlet_spawn`. Pre-compiled Core `INSERT` cut calls `-27.6%` (`436,835`) and raised `c=250` `2.91×` (`197.7 → 575.7/s`).
87. **Why did `c=5,000` fail in the single-worker TCP sweep?** Event-loop accept-queue saturation: only `1,139/5,000` sockets stayed live, causing `38.61%` TCP errors.
88. **Why did RSS grow `160.4 → 318.1 MB` in the 5-min stability test?** SQLite `mmap_size=256 MB` + `cache_size=128 MB` page mapping as the DB grew—not proven as a Python heap leak, which must be confirmed in a 30-min PG16 Linux soak.
89. **Why use `3` trials per stage and take the median?** Reduces OS scheduling/thermal noise on laptops and prevents cherry-picking a lucky peak run.
90. **What is the difference between `PASS`, `WARNING`, `FAIL`, `BLOCKED`, and `NOT RUN`?** `PASS` met all SLOs; `WARNING` completed with soft SLO breach (e.g., `p95 > 500 ms` or mmap RSS note); `FAIL` breached error/emergency stop; `BLOCKED` lacked required infra (WSL2/Docker); `NOT RUN` was intentionally skipped/upstream-blocked.
