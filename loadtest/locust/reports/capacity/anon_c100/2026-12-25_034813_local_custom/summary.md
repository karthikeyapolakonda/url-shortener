# Locust Load Test Report — Verdict: **PASS**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54692` |
| Profile / Workload | `custom` / `anonymous` |
| User Classes | `AnonymousRedirectUser` |
| Users / Spawn Rate | `100` / `25.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:48:13.968355+00:00` → `2026-12-25T03:48:38.155820+00:00` (`24.19s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 43261 |
| Successful / Failed | 43261 / 0 (0.0%) |
| Throughput (RPS) | 1788.53 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 31.14 / 28.0 / 39.0 / 49.0 / 100.0 / 347.83 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "307": 43261
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /{short_code} [anon] | 43261 | 0 | 1789.97 | 31.14 | 28.0 | 39.0 | 49.0 | 100.0 | 347.83 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 89.9,
  "load_generator_rss_mb": 80.9,
  "postgres_pool": {
    "size": 5,
    "checked_out": 0,
    "overflow": 0
  },
  "db_pool_wait_ms": "NOT AVAILABLE",
  "redis_cache": {
    "mode": "memory",
    "circuit_breaker_state": "closed"
  },
  "redis_streams": {
    "mode": "memory",
    "circuit_breaker_state": "closed"
  },
  "analytics_backlog": {
    "backend": "memory",
    "queue_depth": 0,
    "enqueued_total": 39582,
    "flushed_total": 39383,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 2963,
  "cache_l1_hit_rate": 0.9249
}
```

## Threshold Notes & Violations

- None — all configured thresholds passed.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 0, "deleted": 0, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
