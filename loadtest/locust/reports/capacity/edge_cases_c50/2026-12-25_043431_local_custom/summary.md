# Locust Load Test Report — Verdict: **PASS**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:50849` |
| Profile / Workload | `custom` / `edge_cases` |
| User Classes | `EdgeCaseRedirectUser` |
| Users / Spawn Rate | `50` / `15.0/s` |
| Start / Finish (UTC) | `2026-12-25T04:34:31.714525+00:00` → `2026-12-25T04:34:46.020308+00:00` (`14.31s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 5487 |
| Successful / Failed | 5487 / 0 (0.0%) |
| Throughput (RPS) | 383.36 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 13.92 / 12.0 / 30.0 / 41.0 / 89.0 / 198.33 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "307": 1657,
  "404": 2183,
  "410": 1647
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /{cold_code} [307] | 1657 | 0 | 116.09 | 9.65 | 6.0 | 21.0 | 33.0 | 62.0 | 192.77 |
| GET | GET /{expired_code} [expected-410] | 1647 | 0 | 115.39 | 15.22 | 11.0 | 29.0 | 38.0 | 87.0 | 197.79 |
| GET | GET /{missing_code} [expected-404] | 2183 | 0 | 152.94 | 16.17 | 12.0 | 30.0 | 41.0 | 89.0 | 198.33 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 53.0,
  "load_generator_rss_mb": 70.6,
  "postgres_pool": "NOT AVAILABLE",
  "db_pool_wait_ms": "NOT AVAILABLE",
  "redis_cache": "NOT AVAILABLE",
  "redis_streams": "NOT AVAILABLE",
  "analytics_backlog": "NOT AVAILABLE",
  "cache_l1_entries": "NOT AVAILABLE",
  "cache_l1_hit_rate": "NOT AVAILABLE"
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
