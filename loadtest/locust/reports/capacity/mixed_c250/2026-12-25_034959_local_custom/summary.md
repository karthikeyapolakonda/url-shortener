# Locust Load Test Report — Verdict: **FAIL**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54692` |
| Profile / Workload | `custom` / `mixed` |
| User Classes | `MixedTrafficUser` |
| Users / Spawn Rate | `250` / `50.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:49:59.155748+00:00` → `2026-12-25T03:50:21.366488+00:00` (`22.2s`) |
| Auto-Stop Triggered | `True` p95 latency 3100.0 ms exceeded emergency threshold 2500.0 ms |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 4074 |
| Successful / Failed | 4074 / 0 (0.0%) |
| Throughput (RPS) | 183.49 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 617.63 / 6400.0 / 9500.0 / 9600.0 / 9756.29 / 9756.29 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "200": 636,
  "201": 322,
  "307": 3116
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /api/analytics/breakdown | 27 | 0 | 1.42 | 6247.48 | 6400.0 | 9500.0 | 9600.0 | 9756.29 | 9756.29 |
| GET | GET /api/analytics/popular | 43 | 0 | 2.26 | 1721.71 | 1100.0 | 3800.0 | 3800.0 | 4453.69 | 4453.69 |
| GET | GET /api/analytics/summary | 55 | 0 | 2.89 | 1818.11 | 940.0 | 4800.0 | 6000.0 | 7400.0 | 7412.36 |
| GET | GET /api/analytics/timeseries | 44 | 0 | 2.32 | 1615.89 | 690.0 | 4700.0 | 6200.0 | 8200.0 | 8239.17 |
| GET | GET /api/links | 374 | 0 | 19.68 | 1483.4 | 890.0 | 3800.0 | 4700.0 | 6200.0 | 8536.62 |
| GET | GET /{short_code} [mixed] | 3116 | 0 | 163.97 | 264.5 | 140.0 | 540.0 | 900.0 | 2800.0 | 2839.71 |
| PATCH | PATCH /api/links/{short_code} | 93 | 0 | 4.89 | 1473.52 | 1000.0 | 3400.0 | 4300.0 | 5984.49 | 5984.49 |
| POST | POST /api/links | 290 | 0 | 15.26 | 1875.82 | 1300.0 | 3900.0 | 4800.0 | 6500.0 | 7386.63 |
| POST | POST /api/links/bulk | 32 | 0 | 1.68 | 1325.76 | 830.0 | 3300.0 | 3800.0 | 6000.0 | 6018.24 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 33.2,
  "load_generator_rss_mb": 81.1,
  "postgres_pool": {
    "size": 5,
    "checked_out": 14,
    "overflow": 10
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
    "enqueued_total": 113861,
    "flushed_total": 113756,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 3306,
  "cache_l1_hit_rate": 0.95
}
```

## Threshold Notes & Violations

- Run terminated early by automatic safety stop condition.
- Redirect p95 4300.0 ms > target 500.0 ms.
- Redirect p99 5984.5 ms > target 1000.0 ms.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 450, "deleted": 450, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
