# Real Redis 7 Benchmark Report (`GitHub Actions`)

**Status:** **`NOT RUN`** (awaiting approval to trigger `.github/workflows/integration-postgres-redis.yml`)  
**Target Runner Architecture:** GitHub-hosted `ubuntu-latest` (`x86_64`).  
**Honesty Notice:** Zero real Redis 7 RTT, `keyspace_hits`, `evicted_keys`, or AOF Stream throughput numbers exist yet. Historical `memory://` in-process results are **not** Redis 7 measurements.

## Artifact Fields Auto-Captured Once Workflow Runs
- `raw/redis_cache_policy.txt` (`allkeys-lru`, `appendonly no`)
- `raw/redis_streams_policy.txt` (`noeviction`, `appendonly yes`, `appendfsync everysec`)
- `raw/redis_cache_latency.txt` & `raw/redis_streams_latency.txt` (`redis-cli --latency -c 10`)
- `raw/infra_*.txt` (`INFO memory`, `INFO stats`, `INFO persistence`, `XPENDING stream:v1:clicks cg_analytics_v1`)
- `raw/rate_limit_verify.txt` (production-default HTTP `429` count across 135 requests before benchmark overrides)
