# System Design

## Request Lifecycle — Short-Link Redirect

```mermaid
sequenceDiagram
    participant C as Client
    participant F as FastRedirectASGIMiddleware
    participant RL as Redis Lua Rate Limiter
    participant L1 as L1 LRU+TTL
    participant L2 as Redis L2 Cache
    participant SF as Singleflight
    participant DB as Core Read (PgBouncer / PG)
    participant AN as Analytics (Streams / Outbox / Memory)

    C->>F: GET /{short_code}
    F->>RL: INCR+EXPIRE Lua (1 RTT)
    alt Over limit
        RL-->>C: 429 Too Many Requests + Retry-After
    end
    F->>L1: O(1) lookup (sampled LRU promotion)
    alt L1 Hit
        L1-->>F: CachedLink
    else L1 Miss
        F->>L2: GET url:v1:link:{code}
        alt L2 Hit
            L2-->>F: CachedLink -> fill L1
        else L2 Miss
            F->>SF: Coalesce concurrent misses per key
            SF->>DB: Compiled Core SELECT (no ORM session)
            DB-->>SF: Target row or NULL (negative cached)
        end
    end
    alt Password protected
        F-->>C: Pass through to unlock endpoint (401 / form)
    else Expired
        F-->>C: 410 Gone
    else Missing / Inactive
        F-->>C: 404 Not Found
    else Valid active
        F->>AN: Enqueue / XADD / Outbox insert (salted ip_hash)
        F-->>C: 307 Temporary Redirect + Security Headers
    end
```

## Key Design Decisions

- **Temporary redirects (`307`) by default** prevent browsers and CDNs from permanently caching targets, preserving analytics visibility, expiration enforcement, and target updates.
- **No pre-insert existence SELECT** on random short codes: relies on PostgreSQL/SQLite `UNIQUE` constraint and retries on `IntegrityError` up to `MAX_GENERATION_RETRIES`.
- **Idempotency-Key header** on `POST /api/links` prevents duplicate links on client retries.
- **Optimistic concurrency** (`version` column + `expected_version` check) prevents lost updates on concurrent `PATCH /api/links/{code}` calls.
- **API Versioning:** Both `/api/*` (preserving existing Next.js frontend contracts) and `/api/v1/*` mount the exact same routers.
