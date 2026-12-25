# Locust Load Test Report — Verdict: **PASS**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54115` |
| Profile / Workload | `custom` / `mixed` |
| User Classes | `MixedTrafficUser` |
| Users / Spawn Rate | `100` / `25.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:56:28.137061+00:00` → `2026-12-25T03:56:53.313439+00:00` (`25.19s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 12076 |
| Successful / Failed | 12076 / 0 (0.0%) |
| Throughput (RPS) | 479.43 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 49.26 / 130.0 / 570.0 / 1200.0 / 2900.0 / 4565.77 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "200": 1970,
  "201": 1066,
  "307": 9040
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /api/analytics/breakdown | 129 | 0 | 5.32 | 99.2 | 18.0 | 330.0 | 590.0 | 1100.0 | 1145.43 |
| GET | GET /api/analytics/popular | 134 | 0 | 5.53 | 76.04 | 64.0 | 130.0 | 160.0 | 270.0 | 399.31 |
| GET | GET /api/analytics/summary | 118 | 0 | 4.87 | 122.29 | 110.0 | 200.0 | 240.0 | 580.0 | 616.46 |
| GET | GET /api/analytics/timeseries | 114 | 0 | 4.7 | 93.76 | 80.0 | 170.0 | 220.0 | 280.0 | 298.8 |
| GET | GET /api/links | 1199 | 0 | 49.46 | 84.84 | 72.0 | 150.0 | 180.0 | 300.0 | 618.53 |
| GET | GET /{short_code} [mixed] | 9040 | 0 | 372.9 | 16.32 | 7.0 | 44.0 | 73.0 | 150.0 | 522.83 |
| PATCH | PATCH /api/links/{short_code} | 276 | 0 | 11.39 | 251.07 | 120.0 | 570.0 | 1200.0 | 2800.0 | 3107.54 |
| POST | POST /api/links | 980 | 0 | 40.43 | 210.53 | 120.0 | 330.0 | 670.0 | 2000.0 | 4565.77 |
| POST | POST /api/links/bulk | 86 | 0 | 3.55 | 254.01 | 130.0 | 450.0 | 630.0 | 2900.0 | 2913.82 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 71.3,
  "load_generator_rss_mb": 76.0,
  "postgres_pool": {
    "size": 5,
    "checked_out": 6,
    "overflow": 1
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
    "queue_depth": 14,
    "enqueued_total": 9063,
    "flushed_total": 9021,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 3169,
  "cache_l1_hit_rate": 0.7665
}
```

## Threshold Notes & Violations

- None — all configured thresholds passed.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 1410, "deleted": 1410, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
