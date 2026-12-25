# Locust Load Test Report — Verdict: **PASS**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54115` |
| Profile / Workload | `custom` / `mixed` |
| User Classes | `MixedTrafficUser` |
| Users / Spawn Rate | `250` / `50.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:56:55.173634+00:00` → `2026-12-25T03:57:20.503318+00:00` (`25.33s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 14432 |
| Successful / Failed | 14432 / 0 (0.0%) |
| Throughput (RPS) | 569.8 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 230.79 / 900.0 / 1600.0 / 2100.0 / 3200.0 / 7792.47 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "200": 2400,
  "201": 1080,
  "307": 10952
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /api/analytics/breakdown | 135 | 0 | 5.53 | 197.59 | 27.0 | 850.0 | 1400.0 | 1998.34 | 1998.34 |
| GET | GET /api/analytics/popular | 145 | 0 | 5.94 | 755.92 | 820.0 | 1300.0 | 1600.0 | 2100.0 | 2287.76 |
| GET | GET /api/analytics/summary | 147 | 0 | 6.02 | 804.92 | 890.0 | 1100.0 | 1300.0 | 1800.0 | 1934.2 |
| GET | GET /api/analytics/timeseries | 159 | 0 | 6.51 | 768.06 | 820.0 | 1300.0 | 1700.0 | 2100.0 | 2475.28 |
| GET | GET /api/links | 1525 | 0 | 62.43 | 760.02 | 830.0 | 1200.0 | 1600.0 | 1900.0 | 3274.34 |
| GET | GET /{short_code} [mixed] | 10952 | 0 | 448.34 | 51.02 | 12.0 | 58.0 | 110.0 | 940.0 | 2463.82 |
| PATCH | PATCH /api/links/{short_code} | 289 | 0 | 11.83 | 812.63 | 850.0 | 1300.0 | 1700.0 | 3200.0 | 6481.04 |
| POST | POST /api/links | 975 | 0 | 39.91 | 926.39 | 900.0 | 1600.0 | 1900.0 | 3200.0 | 7792.47 |
| POST | POST /api/links/bulk | 105 | 0 | 4.3 | 934.42 | 900.0 | 1500.0 | 2100.0 | 2700.0 | 3403.85 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 80.3,
  "load_generator_rss_mb": 84.6,
  "postgres_pool": {
    "size": 5,
    "checked_out": 15,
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
    "queue_depth": 1441,
    "enqueued_total": 19886,
    "flushed_total": 17945,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 3977,
  "cache_l1_hit_rate": 0.8631
}
```

## Threshold Notes & Violations

- None — all configured thresholds passed.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 1500, "deleted": 1500, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
