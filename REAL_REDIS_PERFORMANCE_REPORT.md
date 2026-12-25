# Real Redis 7 Performance Report

**Date:** `2026-12-25` | **Status:** **`BLOCKED`** (no Docker, WSL2, or native `redis-server` on Windows 11 Home ARM64 host).  
**Honesty Notice:** **Zero** real Redis 7 RTT, `INFO stats`, eviction, or AOF Streams throughput numbers were measured in Phase 12. Historical `memory://` in-process emulation results are strictly labeled and are **not** Redis 7 network benchmarks.

---

## 1. Dual-Instance Redis 7 Topology (`docker-compose.yml`)

| Role | Image | Policy | Persistence | Subsystem Ownership | Live Status |
|---|---|---|---|---|---|
| `redis-cache` (`:6379`) | `redis:7-alpine` (`linux/arm64`) | `allkeys-lru`, `256mb` | Disabled (`--save "" --appendonly no`) | L2 link cache (`delete_and_fence`), rate limiter, Pub/Sub invalidations | **BLOCKED** |
| `redis-streams` (`:6380`) | `redis:7-alpine` (`linux/arm64`) | `noeviction`, `512mb` | `appendonly yes`, `appendfsync everysec` | Durable Streams (`stream:v1:clicks`, group `cg_analytics_v1`, `XAUTOCLAIM`, DLQ) | **BLOCKED** |

- `STRICT_INFRA_MODE=true` rejects `memory://` on both `REDIS_CACHE_URL` and `REDIS_STREAMS_URL`.
- Pub/Sub timeout mismatch guard verified (`REDIS_PUBSUB_SOCKET_TIMEOUT_SECONDS=5.0` > `REDIS_PUBSUB_POLL_TIMEOUT_SECONDS=1.0`).
- **Phase 12 Bug Fix:** When `redis-streams` is unavailable under `ANALYTICS_BACKEND=streams` + `durable`, fallback rows written to PostgreSQL `analytics_outbox` are now automatically drained by `drain_outbox_fallback_once()` inside both `analytics_worker.py` and `analytics_service.py._run_loop()`.

---

## 2. Historical Non-Redis Baseline (`memory://` Emulation — Reference Only)

| Metric | Verified `memory://` Result | Real Redis 7 Equivalent |
|---|---|---|
| Singleflight 1-key stampede (`100/250/500/1000`) | `1` DB `SELECT` at every tier (`0%` err) | `NOT RUN` (`BLOCKED`) |
| Dead-socket Redis fail-open | `/health/live=200`, `/health/ready=503`, `5/5` `307`, CB `"open"` | `NOT RUN` (`BLOCKED`) |
| Rate limiter exactness | `200:200, 429:200` (`read` isolation `50/50`) | `NOT RUN` (`BLOCKED`) |
| `redis-cli --latency -c 10` | N/A (`memory://` is in-process) | `raw/redis_{cache,streams}_latency.txt` (`BLOCKED`) |
| `keyspace_hits` / `misses` / `evicted_keys` | N/A | `raw/infra_*.txt` (`BLOCKED`) |

---

## 3. Security Reminder

Rotate the Upstash Redis password previously pasted in chat history before configuring live production credentials. Do **not** point `run_real_infra_validation.sh` or `docker-compose.locust.yml` at Upstash.
