# Locust Load Test Report — Verdict: **PASS**

| Field | Value |
|---|---|
| Environment | `local` |
| Target Host | `http://127.0.0.1:54692` |
| Profile / Workload | `custom` / `anonymous` |
| User Classes | `AnonymousRedirectUser` |
| Users / Spawn Rate | `250` / `50.0/s` |
| Start / Finish (UTC) | `2026-12-25T03:48:39.057191+00:00` → `2026-12-25T03:49:04.014704+00:00` (`24.95s`) |
| Auto-Stop Triggered | `False`  |

## Overall Summary

| Metric | Value |
|---|---:|
| Total Requests | 37510 |
| Successful / Failed | 37510 / 0 (0.0%) |
| Throughput (RPS) | 1503.23 |
| Avg / p50 / p90 / p95 / p99 / Max (ms) | 114.38 / 100.0 / 200.0 / 220.0 / 350.0 / 853.48 |
| HTTP 5xx / Conn Errors | 0 / 0 |

## HTTP Status Distribution

```json
{
  "307": 37510
}
```

## Endpoint Breakdown

| Method | Name | Reqs | Fails | RPS | Avg ms | p50 | p90 | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GET | GET /{short_code} [anon] | 37510 | 0 | 1503.73 | 114.38 | 100.0 | 200.0 | 220.0 | 350.0 | 853.48 |

## Resource & Ops Telemetry

```json
{
  "backend_cpu_pct": "NOT AVAILABLE",
  "backend_memory_mb": "NOT AVAILABLE",
  "load_generator_cpu_pct": 94.4,
  "load_generator_rss_mb": 90.6,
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
    "enqueued_total": 79374,
    "flushed_total": 79063,
    "rejected_total": 0,
    "dead_lettered_total": 0
  },
  "cache_l1_entries": 2997,
  "cache_l1_hit_rate": 0.9621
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
