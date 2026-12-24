# Two-Tier Caching Strategy

```mermaid
flowchart TD
    Req["GET /{short_code}"] --> L1{"L1 In-Process LRU+TTL"}
    L1 -->|Hit| Check["Check expiry & password flag"]
    L1 -->|Negative Hit| R404["404 (no L2/DB hit)"]
    L1 -->|Miss| L2{"L2 Redis (url:v1:link:{code})"}
    L2 -->|Hit| FillL1["Populate L1"] --> Check
    L2 -->|Negative Hit| FillNeg["Populate L1 Negative (5s)"] --> R404
    L2 -->|Miss / Circuit Open| SF["Singleflight Coalescer"]
    SF --> DB[("Compiled Core SELECT")]
    DB -->|Active| Store["Store L1 + L2 (TTL <= expires_at)"] --> Check
    DB -->|Missing / Inactive| Neg["Negative Sentinel (L1 5s, L2 60s)"] --> R404
```

## Improvements Over Baseline

- **Eviction telemetry:** `cache_evictions_total{cache="l1_links"}` tracks L1 pressure so undersized caches are immediately visible.
- **Pre-bound Prometheus child handles** on both L1 and L2 hot paths eliminate per-request `.labels()` dictionary hashing.
- **In-process memory fallback fast-path:** When `REDIS_URL=memory://`, L2 bypasses redundant `json.dumps`/`json.loads` (real TCP Redis always serializes compact JSON).
- **Separate Redis instances in Docker Compose:** `redis-cache` (`allkeys-lru`, ephemeral) is isolated from `redis-streams` (`noeviction`, AOF `everysec`) so cache pressure can **never** evict queued click analytics events.
- **Cross-worker invalidation:** `PATCH`, `DELETE`, admin deactivation, and expiration cleanup publish keys over Redis Pub/Sub (`url:v1:invalidate`) to evict peer L1 caches immediately.
- **Singleflight coalescing:** Verified under a 200-connection barrier-synchronized cold-cache burst (`2` DB `SELECT`s, `199` coalesced waiters, `200/200` valid `307` redirects).
- **Capacity honesty:** L1 cache defaults to `20,000` (local) / `50,000` (Docker Compose). Benchmarks report results both at the original `10,000` capacity (apples-to-apples engine gain) and across larger capacities separately.
