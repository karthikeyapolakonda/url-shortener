# Redis Performance & Caching Architecture Report — Stub URL Shortener (`v3.0.0`)

> **Redis Distinction:** Local capacity, stampede, and dead-socket fail-open tests ran against **`REDIS_URL=memory://` in-process emulation** (or an unbound local TCP port for outage injection) — **NOT** Redis 7 server. Live Redis 7 throughput, `INFO memory`, AOF `everysec` fsync durability, and cross-container Pub/Sub latency are explicitly marked **`BLOCKED`**. *(Earlier in the session, a single live Upstash TLS `rediss://` Redis `8.4.0` smoke test passed `PING` at `20.8–21.4 ms` warm — **not** load-tested to protect free-tier quotas.)*

---

## 1. Dual-Redis & Two-Tier Cache Architecture

| Component | Configuration | Policy / Persistence | Failure Behavior |
|---|---|---|---|
| **L1 Process Cache** | Bounded `OrderedDict` LRU+TTL (`20,000` default, `50,000` Compose, `60 s` TTL, `5 s` negative TTL) | Sampled promotion (`& 7`) avoids per-hit list pointer churn | Process-local; evicted via Pub/Sub + local `_l1_epochs` |
| **L2 Cache Redis (`REDIS_CACHE_URL`)** | `redis:7-alpine`, `maxmemory 256mb` | **`allkeys-lru`**, no disk persistence (`--save "" --appendonly no`) | Circuit breaker opens; redirects fail open to DB / L1 |
| **Streams Redis (`REDIS_STREAMS_URL`)** | `redis:7-alpine`, `maxmemory 512mb` | **`noeviction` + AOF `everysec`** (cache LRU never drops click events) | Durable policy falls back to PostgreSQL `analytics_outbox` |
| **Invalidation Bus (Pub/Sub)** | Separate polling timeout (`1.0 s`) < socket timeout (`5.0 s`) | Bounded reconnect backoff, graceful cancellation | Prevents spurious 1-second timeout reconnect warnings |

### Key Redis Correctness Primitives
1. **Cache-fencing against stale resurrection (`link_cache.py` + `redis_client.py`):** On update/delete, `delete_and_fence` atomically deletes `url:v1:link:{code}` and sets `url:v1:fence:{code}` (`15 s` TTL). Cold-miss L2 fills run `_SET_IF_UNFENCED_LUA` so an in-flight DB read cannot overwrite a concurrent delete.
2. **Local epoch guard:** Bounded `_l1_epochs` (`max 50,000` entries + `_l1_epoch_floor`) blocks stale local L1 writes after invalidation.
3. **Atomic Lua rate limiter:** Single `EVAL` increments counter + sets TTL on first hit, eliminating `INCR`/`EXPIRE` race windows across replicas.
4. **Strict startup guard (`STRICT_INFRA_MODE=true`):** Refuses `memory://` for `REDIS_CACHE_URL` and (when `ANALYTICS_BACKEND=streams`) `REDIS_STREAMS_URL`.

---

## 2. Verified Local Cache & Stampede Results (`memory://`, `CACHE_PREWARM_LIMIT=0`)

### Hot-Cache L1 Hits (`1` worker, 3 trials × 20K reqs/stage)
- `c=100`: **`9,467.6` median RPS** (`p50=8.51 ms`, `p95=14.24 ms`, `p99=45.80 ms`, `0` DB `SELECT`s, `100%` L1 hit)
- `c=500`: **`5,104.6` median RPS** (`p50=91.23 ms`, `p95=190.01 ms`, `p99=228.94 ms`, `0` DB `SELECT`s)
- `c=1,000`: **`4,707.8` median RPS** (`p50=187.54 ms`, `p95=399.58 ms`, `p99=407.65 ms`, `0` DB `SELECT`s)
- `c=2,000`: `4,573.3` median RPS (`p95=623.01 ms`; in trials 2–3, `67` and `933` keys expired past `60 s` L1 TTL and hit L2 `memory://` with `0` DB `SELECT`s)

### Genuine Cold-Cache Stampede (`1` brand-new key per stage, TCP barrier, zero flushes)

| Synchronized Clients | DB `SELECT`s | Coalesced Waiters | L1 Misses | HTTP `307` | RPS | p95 (ms) | Error % |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | **1** | 99 | 100 | 100/100 | 2,982.6 | 26.16 | 0.00% |
| 250 | **1** | 249 | 250 | 250/250 | 5,047.3 | 31.74 | 0.00% |
| 500 | **1** | 499 | 500 | 500/500 | 6,504.4 | 54.90 | 0.00% |
| 1,000 | **1** | 719 | 720 | 1,000/1,000 | 5,929.5 | 91.76 | 0.00% |

### Rate-Limiter Overhead & Atomic Enforcement (`memory://`)
- **Redirect rate-limit overhead** (`c=500`, `10K` hot reqs, `limit=100,000/min`): **`5,536.7 RPS`**, `p95=127.19 ms`, `0.00%` errors.
- **Atomic per-key limit (`limit=200`, `400` concurrent):** exact **`{"200": 200, "429": 200}`**.
- **Per-key isolation:** `read` key returned **`50/50` HTTP `200`** immediately after `limited` key hit `429`.

### Dead-Socket Redis Outage Verification (`reliability_results.json`)
Pointing `REDIS_CACHE_URL` at an unbound `127.0.0.1` port (`timeout=0.2 s`, `threshold=2`):
- `GET /health/live` → **`200`**
- `GET /health/ready` → **`503`** (`"redis_cache": "error"`, `"database": "ok"`)
- `5/5` redirects → **`307`** (graceful fail-open!)
- `ops["redis_cache"]["circuit_breaker_state"]` → **`"open"`**

---

## 3. Blocked Real Redis 7 Validations

| Test | Status | Notes |
|---|---|---|
| Live Redis 7 L2 GET/SET latency & command/s | `BLOCKED` | No local `redis-server` / Docker |
| Real 2-process Lua rate limiter (`800` increments) | `BLOCKED` locally | Implemented in `.github/workflows/ci.yml` |
| Real Redis 7 `delete_and_fence` + `_SET_IF_UNFENCED_LUA` | `BLOCKED` locally | Implemented in `.github/workflows/ci.yml` |
| Real Redis 7 Streams `XAUTOCLAIM` + AOF restart recovery | `BLOCKED` locally | Requires Docker/Linux |
| Cross-replica Pub/Sub L1 invalidation latency | `BLOCKED` locally | Requires multi-replica Redis 7 |
| Redis L2 memory growth under 100K+ keys | `BLOCKED` locally | Requires real Redis 7 |
