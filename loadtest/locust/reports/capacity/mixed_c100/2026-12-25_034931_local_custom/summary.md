# Locust Load Test Report — Verdict: **WARNING**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54692` |
| Profile / Workload | `custom` / `mixed` |
| User Classes | `MixedTrafficUser` |
| Users / Spawn Rate | `100` / `25.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:49:31.110735+00:00` → `2026-12-25T03:49:57.410778+00:00` (`26.3s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 4651 |
| Successful / Failed | 4651 / 0 (0.0%) |
| Throughput (RPS) | 176.86 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 292.68 / 3900.0 / 6500.0 / 7600.0 / 7890.34 / 7890.34 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "200": 758,
  "201": 367,
  "307": 3526
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /api/analytics/breakdown | 50 | 0 | 1.99 | 4056.57 | 3900.0 | 6500.0 | 7600.0 | 7890.34 | 7890.34 |
| GET | GET /api/analytics/popular | 40 | 0 | 1.59 | 585.51 | 410.0 | 1300.0 | 2500.0 | 3100.0 | 3108.98 |
| GET | GET /api/analytics/summary | 36 | 0 | 1.43 | 952.1 | 890.0 | 2400.0 | 2500.0 | 3154.71 | 3154.71 |
| GET | GET /api/analytics/timeseries | 39 | 0 | 1.55 | 825.66 | 710.0 | 2300.0 | 2400.0 | 2500.0 | 2520.42 |
| GET | GET /api/links | 495 | 0 | 19.73 | 750.93 | 540.0 | 1600.0 | 2400.0 | 3100.0 | 3262.69 |
| GET | GET /{short_code} [mixed] | 3526 | 0 | 140.54 | 72.91 | 38.0 | 160.0 | 220.0 | 290.0 | 2460.52 |
| PATCH | PATCH /api/links/{short_code} | 98 | 0 | 3.91 | 826.42 | 720.0 | 1500.0 | 2100.0 | 3264.95 | 3264.95 |
| POST | POST /api/links | 330 | 0 | 13.15 | 979.65 | 850.0 | 2300.0 | 2600.0 | 3300.0 | 4201.32 |
| POST | POST /api/links/bulk | 37 | 0 | 1.47 | 957.95 | 860.0 | 2200.0 | 2600.0 | 2600.0 | 2643.71 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 32.4,
  "load_generator_rss_mb": 75.9,
  "postgres_pool": {
    "size": 5,
    "checked_out": 9,
    "overflow": 7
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
    "queue_depth": 29,
    "enqueued_total": 111110,
    "flushed_total": 111078,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 3411,
  "cache_l1_hit_rate": 0.9506
}
```

## Threshold Notes & Violations

- Redirect p95 2100.0 ms > target 500.0 ms.
- Redirect p99 3264.9 ms > target 1000.0 ms.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 515, "deleted": 515, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
