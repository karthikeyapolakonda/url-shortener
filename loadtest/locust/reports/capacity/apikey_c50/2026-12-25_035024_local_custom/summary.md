# Locust Load Test Report — Verdict: **PASS**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54692` |
| Profile / Workload | `custom` / `api_key` |
| User Classes | `APIKeyUser` |
| Users / Spawn Rate | `50` / `10.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:50:24.452638+00:00` → `2026-12-25T03:50:44.700884+00:00` (`20.23s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 1749 |
| Successful / Failed | 1749 / 0 (0.0%) |
| Throughput (RPS) | 86.43 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 358.96 / 200.0 / 1100.0 / 1800.0 / 2500.0 / 2984.33 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "200": 925,
  "201": 300,
  "401": 194,
  "403": 330
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /api/auth/me [expected-401-bad-key] | 194 | 0 | 10.12 | 186.19 | 66.0 | 470.0 | 650.0 | 950.0 | 1478.17 |
| GET | GET /api/links [api-key:read] | 724 | 0 | 37.78 | 413.64 | 140.0 | 1000.0 | 1600.0 | 2500.0 | 2984.33 |
| GET | GET /api/links [expected-200-or-429-key-limit] | 201 | 0 | 10.49 | 428.01 | 200.0 | 1000.0 | 1300.0 | 1800.0 | 2650.36 |
| POST | POST /api/links [api-key:write] | 300 | 0 | 15.65 | 413.26 | 150.0 | 1100.0 | 1800.0 | 2400.0 | 2734.78 |
| POST | POST /api/links [expected-403-scope] | 330 | 0 | 17.22 | 249.13 | 89.0 | 580.0 | 860.0 | 1900.0 | 2213.39 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 22.4,
  "load_generator_rss_mb": 73.8,
  "postgres_pool": {
    "size": 5,
    "checked_out": 8,
    "overflow": 3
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
    "enqueued_total": 114501,
    "flushed_total": 114501,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 3200,
  "cache_l1_hit_rate": 0.9493
}
```

## Threshold Notes & Violations

- None — all configured thresholds passed.

## Top Errors

- None

## Test-Owned Data Cleanup

`{"requested": 300, "deleted": 300, "failed_batches": 0}`

## Limitations & Caveats

- HTTP load measurements reflect network + edge + app latency; they do not prove DB transaction safety.
- Analytics durability / crash recovery require infrastructure-level tests (not HTTP response codes alone).
- Unavailable host-level metrics (CPU, RAM, PG wait time) are labeled NOT AVAILABLE.
