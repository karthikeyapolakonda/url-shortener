# Locust Load Test Report — Verdict: **WARNING**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54692` |
| Profile / Workload | `custom` / `anonymous` |
| User Classes | `AnonymousRedirectUser` |
| Users / Spawn Rate | `500` / `100.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:49:05.926154+00:00` → `2026-12-25T03:49:30.171784+00:00` (`24.25s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 25691 |
| Successful / Failed | 25691 / 0 (0.0%) |
| Throughput (RPS) | 1059.42 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 367.47 / 260.0 / 500.0 / 560.0 / 2600.0 / 12333.75 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "307": 25691
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /{short_code} [anon] | 25691 | 0 | 1059.89 | 367.47 | 260.0 | 500.0 | 560.0 | 2600.0 | 12333.75 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 90.4,
  "load_generator_rss_mb": 104.8,
  "postgres_pool": {
    "size": 5,
    "checked_out": 1,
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
    "queue_depth": 85,
    "enqueued_total": 104728,
    "flushed_total": 104143,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 3000,
  "cache_l1_hit_rate": 0.9513
}
```

## Threshold Notes & Violations

- Redirect p95 560.0 ms > target 500.0 ms.
- Redirect p99 2600.0 ms > target 1000.0 ms.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 0, "deleted": 0, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
