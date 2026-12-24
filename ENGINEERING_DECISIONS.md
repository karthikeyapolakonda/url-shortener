# Engineering Decisions (ADRs)

---

## ADR-01: Pure-ASGI Fast Redirect Middleware (`FastRedirectASGIMiddleware`)
- **Problem:** FastAPI router matching + dependency injection overhead consumed ~85% of per-redirect CPU on hot `GET /{short_code}` traffic.
- **Alternatives:** (1) Standard FastAPI route only; (2) separate Go/Rust redirect service; (3) pure-ASGI bypass inside the same app.
- **Decision:** Pure-ASGI middleware sharing the exact same cache, rate limiter, analytics, and security headers, delegating `?password=` and API paths straight to FastAPI.
- **Guarantees / Failure modes:** Preserves identical `307`/`404`/`410`/`429` contracts and headers. Risk: minor logic duplication with `routes/redirect.py` (mitigated by sharing `resolve_redirect()`, `extract_client_ip()`, and `sanitize_request_id()`).
- **When to revisit:** If redirect RPS exceeds single-node Python CPU limits even with multiple workers (then front hot redirects with CDN/Nginx cache or a dedicated Rust/Go edge service).

---

## ADR-02: Two-Tier Cache (L1 LRU+TTL + L2 Redis) + Epoch & Redis Fence Invalidation
- **Problem:** L2 Redis alone adds network RTT per hot redirect; naive cache-aside allows stale resurrection when `DELETE`/`PATCH` races with an in-flight DB lookup.
- **Alternatives:** (1) Redis-only; (2) L1 with short TTL and no Pub/Sub; (3) distributed lock around reads; (4) versioned cache keys / fence keys.
- **Decision:** Bounded L1 LRU (`20K–50K` entries) + L2 Redis + Pub/Sub invalidation (`url:v1:invalidate`) + **local per-key epoch table** (`_l1_epochs`) + **Redis 15 s delete fence (`url:v1:fence:{code}`)** + atomic `_SET_IF_UNFENCED_LUA` on cold fills + pure delete-on-write on `update_link()`.
- **Consistency guarantees:** Zero extra RTT on L1/L2 cache **hits**. Bounded stale-read window across replicas equals Pub/Sub propagation (~1 ms healthy, capped at `l1_cache_ttl_seconds=60 s` if Pub/Sub drops). Stale resurrection blocked locally (exact) and cross-replica (15 s fence matching `db_command_timeout_seconds=15 s`).
- **When to revisit:** If strict linearizable revocation (<1 ms even during Redis partition) is required, disable L1 caching on sensitive links.

---

## ADR-03: Per-Key In-Process Singleflight Coalescing
- **Problem:** A viral uncached link creates a thundering herd against PostgreSQL.
- **Alternatives:** (1) Redis distributed read lock (adds latency + failure mode); (2) no coalescing; (3) per-process `asyncio.Future` singleflight.
- **Decision:** Per-process `asyncio.Future` table (`_inflight_lookups`) unblocking waiters immediately after L1 fill (before slow L2 Redis write), with `epoch_before` fencing and `if _inflight_lookups.get(code) is future:` cleanup.
- **Trade-offs:** Proven `500 → 1` DB `SELECT` per worker process (`499` coalesced waiters) with zero deadlock risk. Across `R` worker processes, worst-case cold misses = `R` queries (acceptable vs `500 × R`).
- **When to revisit:** If `R` grows very large (>50 replicas) and DB read cost on viral cold keys becomes critical, add probabilistic early expiration (XFetch) or L2 Redis leader lock.

---

## ADR-04: Dual-Backend Durable Analytics (`streams` vs `outbox`) + Idempotent Persistence
- **Problem:** Earlier in-memory queue lost `29,464` events during soak testing and spiked API worker RSS (`133 → 384 MB` in this audit's burst).
- **Alternatives:** (1) Kafka/RabbitMQ (heavy ops); (2) synchronous DB click increment on redirect (destroys redirect throughput); (3) Redis Streams (`streams`) + transactional DB outbox (`outbox`).
- **Decision:** Support **at-least-once delivery + idempotent DB persistence** via `event_id` uniqueness + parameterized multi-row `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING event_id`.
  - Use **`streams`** (separate `noeviction` + AOF `everysec` Redis) on full Docker infrastructure for max throughput and API memory isolation.
  - Use **`outbox`** (with PG `FOR UPDATE SKIP LOCKED`, shared transaction commit — AUD-05 — and exponential idle backoff + local wake) when running without dedicated durable Redis (e.g., Upstash Free `500K cmds/mo` or Render Free).
- **Failure modes:** `memory` mode is **not** crash-safe (dev/bench only). Streams `everysec` risks ≤1 s loss on sudden OS power cut. Outbox adds 1 DB write per click and requires periodic cleanup of `status='processed'` rows only.
- **When to revisit:** At >50K sustained clicks/sec, move raw `click_events` to ClickHouse / TimescaleDB / partitioned PostgreSQL tables and keep hourly `click_rollups` in Postgres.

---

## ADR-05: PgBouncer Transaction Pooling + `NullPool` + Disabled Prepared Statement Caches
- **Problem:** Multi-replica/multi-worker SQLAlchemy pools quickly exceed PostgreSQL `max_connections`. Transaction pooling breaks asyncpg's default prepared statement cache (`DuplicatePreparedStatementError`).
- **Alternatives:** (1) Raising `max_connections` (wastes RAM, degrades PG lock/context-switch performance); (2) session pooling (doesn't multiplex idle connections); (3) PgBouncer transaction pooling + `NullPool` + disabled caches.
- **Decision:** `DB_USE_PGBOUNCER=true`, `DB_USE_NULL_POOL=true`, `statement_cache_size=0`, `prepared_statement_cache_size=0`, randomized `prepared_statement_name_func`. PgBouncer caps backend PG connections at `60 + 10 = 70` vs PG `max_connections=200`.
- **Trade-offs:** Slightly higher per-query parse overhead (no server-side prepared statements) in exchange for safe multiplexing of 500+ app clients over 70 PG backends.

---

## ADR-06: Atomic Lua Rate Limiting + Rightmost Trusted-Hop `X-Forwarded-For`
- **Problem:** `GET → INCR → EXPIRE` races allow bursts and immortal keys; reading `X-Forwarded-For[0]` allows trivial spoofing behind Nginx/Render.
- **Alternatives:** (1) Slowapi/in-memory limiter (breaks across workers); (2) Redis `MULTI/EXEC` (2+ RTTs, still needs care); (3) single-RTT Lua script + rightmost-hop IP extraction (`parts[-TRUSTED_PROXY_HOPS]`).
- **Decision:** `_ATOMIC_INCR_EXPIRE_LUA` guarantees atomic increment + TTL in 1 RTT; `extract_client_ip()` reads `parts[-hops]`; fail-open on Redis outage (with Prometheus `outcome="fail_open"` alertable counter).
- **When to revisit:** If strict DDoS/financial rate limiting requires fail-closed enforcement during Redis outages, add per-route fail-closed policy and edge WAF limits.

---

## ADR-07: Separate Ephemeral `redis-cache` and Durable `redis-streams`
- **Problem:** Running LRU cache eviction and durable analytics Streams on one Redis instance allows hot cache pressure to evict unprocessed analytics events (or `noeviction` to break caching when full).
- **Decision:** Dedicated `REDIS_CACHE_URL` (`allkeys-lru`, no disk) for cache, rate limits, Pub/Sub, JTI revocation, leader lock; dedicated `REDIS_STREAMS_URL` (`noeviction`, AOF `everysec`) for durable analytics Streams.
- **Fallback:** Single-URL hosted deployments (e.g., Upstash Free) still resolve cleanly via `effective_redis_cache_url` / `effective_redis_streams_url` when paired with `ANALYTICS_BACKEND=outbox`.
