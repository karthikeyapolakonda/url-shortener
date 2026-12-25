# Complete Architecture Guide — Stub URL Shortener (`v3.0.0`)

Stub is an asynchronous modular-monolith URL management platform engineered around **low-latency redirects**, **strict multi-tenant security**, **crash-safe click analytics**, and **explicit failure isolation**.

---

## 1. High-Level System Topology

```mermaid
flowchart TB
    Client["Browsers / SDKs / API Clients"] --> Nginx["Nginx 1.27 (least_conn + /metrics RFC1918 ACL)"]
    Nginx --> API["FastAPI API (2 replicas x 4 Uvicorn workers)"]
    API --> L1["In-process L1 LRU+TTL Cache (50K entries)"]
    L1 -->|miss| RC[("Redis 7 Cache (allkeys-lru, 256MB)\n+ Pub/Sub Invalidation")]
    RC -->|miss| SF["Singleflight Coalescer + Core SELECT"]
    SF --> PgB["PgBouncer 1.22.1 (transaction pool=60, NullPool)"]
    API -->|"XADD (noeviction, AOF everysec)"| RS[("Redis 7 Streams (512MB)")]
    API -.->|"Outbox fallback on Streams outage"| PgB
    RS -->|"XREADGROUP / XAUTOCLAIM"| AW["analytics-worker-1 & 2\n(+ periodic outbox fallback drain)"]
    AW --> PgB
    CW["cleanup-worker (Redis leader lock)"] --> PgB
    PgB --> PG[("PostgreSQL 16 (max_connections=200)")]
    API & PG & RC & RS --> Prom["Prometheus (DNS SD per replica) -> Grafana"]
```

Visual SVG: [`benchmark_reports/phase13_portfolio/diagrams/architecture_overview.svg`](benchmark_reports/phase13_portfolio/diagrams/architecture_overview.svg)

---

## 2. Layered Backend Responsibilities

```text
app/main.py                    # Lifespan orchestration, middleware stack, /api + /api/v1 mounting
app/middleware/fast_redirect.py # Outermost pure-ASGI GET /{short_code} fast path
app/middleware/asgi.py         # Body limit, security headers, request/trace ID, metrics
app/middleware/rate_limiter.py # Atomic Redis Lua rate limiter + rightmost trusted XFF parsing
app/api/routes/                # Thin HTTP controllers (auth, links, analytics, domains, admin, health, redirect)
app/api/dependencies/          # DI for AsyncSession, URLService, AnalyticsService, JWT/API-key auth, RBAC
app/services/                  # Business logic (URLService, AuthService, AnalyticsService, QRService)
app/repositories/              # SQLAlchemy queries, keyset pagination, batched inserts/deletes
app/cache/                     # L1 LRU+TTL, Redis gateways (cache vs streams), Lua scripts, Pub/Sub bus
app/db/                        # Async engine, read-replica routing, PgBouncer NullPool, Core redirect query
app/models/                    # SQLAlchemy 2.0 declarative models (13 tables)
app/workers/                   # Standalone analytics worker, cleanup worker, expiration leader loop
app/monitoring/                # Prometheus counters/gauges/histograms + multiprocess collector
```

---

## 3. Request Lifecycle (Hot Redirect vs API)

1. **`FastRedirectASGIMiddleware`** (outermost): intercepts single-segment `GET /{short_code}` (skipping reserved prefixes and `?password=`). Avoids FastAPI routing/DI solving (~43 Python calls/req on L1 hit vs ~944 on full FastAPI stack).
2. **Rate Limiter**: extracts client IP via rightmost trusted proxy hops (`extract_client_ip`), executes 1-RTT atomic Lua `INCR + EXPIRE` on `redis-cache`. Fails open on `RedisUnavailableError` so cache/RL outages never take down redirects.
3. **Two-Tier Cache + Singleflight**:
   - L1 bounded `OrderedDict` LRU+TTL (sampled LRU promotion every 8th hit avoids pointer churn).
   - L2 `redis-cache` JSON lookup with epoch guard (`_key_epoch`) preventing stale L1 backfill.
   - Singleflight coalescer (`_inflight_lookups`) ensures N concurrent cold requests trigger **1** Core `SELECT` (`fetch_redirect_target_core`), unblocking waiters once L1 populates before awaiting L2 `SET`.
4. **Invalidation Fencing**: deletes/updates bump local epoch, evict L1, call Redis Lua `delete_and_fence` (`url:v1:fence:{code}`, 15s TTL), and publish cross-replica eviction on Pub/Sub. In-flight lookups check `set_if_unfenced` and never resurrect deleted/updated links.
5. **Durable Analytics**: emits `PendingClickEvent` (unique `event_id`, salted `ip_hash`—never raw IP) to `streams`, `outbox`, or `memory`.

---

## 4. Middleware Order & Lifespan Shutdown

**Execution order (outermost → innermost):**
`FastRedirectASGIMiddleware` → `MetricsASGIMiddleware` → `CORSMiddleware` → `RequestContextASGIMiddleware` → `SecurityHeadersASGIMiddleware` → `BodySizeLimitASGIMiddleware` → `TrustedHostMiddleware` (when restricted) → FastAPI router.

**Graceful shutdown (`main.py` lifespan `finally`):**
1. Stop `expiration_worker`
2. Stop & flush `analytics_buffer`
3. Stop Redis Pub/Sub `invalidation_bus`
4. Close `redis_cache_gateway` and `redis_streams_gateway`
5. Dispose SQLAlchemy engines (`read_engine` & `engine`)

---

## 5. Dual-Redis & Transactional Outbox Failure Design

- **`redis-cache`** uses `allkeys-lru` with persistence disabled so cached URLs can safely be evicted under memory pressure.
- **`redis-streams`** uses `noeviction` + `appendonly yes` (`appendfsync everysec`) so cache churn never drops durable analytics events.
- **Outbox fallback (Phase 12 fix):** If `redis-streams` fails while `ANALYTICS_BACKEND=streams` and `ANALYTICS_DELIVERY_POLICY=durable`, `ingest_event()` commits to PostgreSQL `analytics_outbox`, and `drain_outbox_fallback_once()` drains pending rows automatically inside both `analytics_worker.py` and `_run_loop()` via `SELECT ... FOR UPDATE SKIP LOCKED`.
- **Circuit Breaker:** Dead Redis trips the per-gateway breaker to `"open"`, `/health/ready` returns `503` (keeping `/health/live = 200`), and redirects continue failing open (`307`).
