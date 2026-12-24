import os

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Sub-millisecond resolution for hot redirect path latency SLO tracking
HTTP_LATENCY_BUCKETS = (
    0.0005,
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status_code"],
)
REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    buckets=HTTP_LATENCY_BUCKETS,
)
REQUESTS_IN_FLIGHT = Gauge(
    "http_requests_in_flight",
    "Number of HTTP requests currently being processed",
    multiprocess_mode="livesum",
)

LINK_REDIRECTS_TOTAL = Counter(
    "link_redirects_total",
    "Redirect endpoint outcomes",
    ["status"],
)
LINK_CREATIONS_TOTAL = Counter(
    "link_creations_total",
    "Short links created",
    ["mode"],
)

CACHE_REQUESTS_TOTAL = Counter(
    "cache_requests_total",
    "Cache lookup outcomes across L1, L2 (Redis), and user cache",
    ["layer", "result"],
)
CACHE_EVICTIONS_TOTAL = Counter(
    "cache_evictions_total",
    "Entries evicted from in-process L1 caches",
    ["cache"],
)
CACHE_SINGLEFLIGHT_COALESCED_TOTAL = Counter(
    "cache_singleflight_coalesced_total",
    "Concurrent cache misses coalesced onto an in-flight DB lookup",
)
CACHE_L1_ENTRIES = Gauge(
    "cache_l1_entries",
    "Current number of entries stored in the L1 in-process link cache",
)
CACHE_PUBSUB_INVALIDATIONS_TOTAL = Counter(
    "cache_pubsub_invalidations_total",
    "Cross-replica L1 cache invalidation events",
    ["direction"],
)

# Pre-bound hot-path metric child handles (eliminates .labels() dict hashing per redirect)
L1_HIT_COUNTER = CACHE_REQUESTS_TOTAL.labels("l1", "hit")
L1_NEG_HIT_COUNTER = CACHE_REQUESTS_TOTAL.labels("l1", "negative_hit")
L1_MISS_COUNTER = CACHE_REQUESTS_TOTAL.labels("l1", "miss")
L2_HIT_COUNTER = CACHE_REQUESTS_TOTAL.labels("l2", "hit")
L2_NEG_HIT_COUNTER = CACHE_REQUESTS_TOTAL.labels("l2", "negative_hit")
L2_MISS_COUNTER = CACHE_REQUESTS_TOTAL.labels("l2", "miss")
L2_ERROR_COUNTER = CACHE_REQUESTS_TOTAL.labels("l2", "error")
L1_EVICTION_COUNTER = CACHE_EVICTIONS_TOTAL.labels("l1_links")

REDIRECT_OK_COUNTER = LINK_REDIRECTS_TOTAL.labels("ok")
REDIRECT_NOT_FOUND_COUNTER = LINK_REDIRECTS_TOTAL.labels("not_found")
REDIRECT_EXPIRED_COUNTER = LINK_REDIRECTS_TOTAL.labels("expired")
FAST_REDIRECT_307_COUNTER = REQUEST_COUNT.labels("GET", "/{short_code}", "307")
FAST_REDIRECT_404_COUNTER = REQUEST_COUNT.labels("GET", "/{short_code}", "404")
FAST_REDIRECT_410_COUNTER = REQUEST_COUNT.labels("GET", "/{short_code}", "410")
FAST_REDIRECT_429_COUNTER = REQUEST_COUNT.labels("GET", "/{short_code}", "429")
FAST_REDIRECT_LATENCY = REQUEST_LATENCY.labels("GET", "/{short_code}")

RATE_LIMIT_DECISIONS_TOTAL = Counter(
    "rate_limit_decisions_total",
    "Rate limiter decisions by bucket and outcome",
    ["bucket", "outcome"],
)
REDIS_CIRCUIT_BREAKER_STATE = Gauge(
    "redis_circuit_breaker_state",
    "Redis cache circuit breaker state (0=closed, 1=open, 2=half_open)",
)
REDIS_UP = Gauge("redis_up", "Redis cache connectivity health (1=up, 0=down)")
REDIS_INSTANCE_CIRCUIT_BREAKER_STATE = Gauge(
    "redis_instance_circuit_breaker_state",
    "Redis circuit breaker state by role (0=closed, 1=open, 2=half_open)",
    ["role"],
)
REDIS_INSTANCE_UP = Gauge(
    "redis_instance_up",
    "Redis connectivity health by role (1=up, 0=down)",
    ["role"],
)

ANALYTICS_EVENTS_ENQUEUED_TOTAL = Counter(
    "analytics_events_enqueued_total",
    "Click events accepted into the analytics ingestion layer",
)
ANALYTICS_EVENTS_FLUSHED_TOTAL = Counter(
    "analytics_events_flushed_total",
    "Click events persisted to the database in batches",
)
ANALYTICS_EVENTS_DROPPED_TOTAL = Counter(
    "analytics_events_dropped_total",
    "Click events dropped (best-effort queue full or explicit exhaustion)",
)
ANALYTICS_EVENTS_REJECTED_TOTAL = Counter(
    "analytics_events_rejected_total",
    "Click events explicitly rejected under durable backpressure",
)
ANALYTICS_EVENTS_DEDUPLICATED_TOTAL = Counter(
    "analytics_events_deduplicated_total",
    "Duplicate click events suppressed by idempotent event_id",
)
ANALYTICS_RETRIES_TOTAL = Counter(
    "analytics_retries_total",
    "Analytics batch/event retry attempts",
)
ANALYTICS_DLQ_TOTAL = Counter(
    "analytics_dlq_total",
    "Click events moved to the dead-letter queue after exhausting retries",
)
ANALYTICS_QUEUE_DEPTH = Gauge(
    "analytics_queue_depth",
    "Current number of buffered or pending click events awaiting flush",
)
ANALYTICS_DLQ_DEPTH = Gauge(
    "analytics_dlq_depth",
    "Current unresolved analytics dead-letter records",
)
ANALYTICS_WORKER_HEARTBEAT = Gauge(
    "analytics_worker_heartbeat_timestamp_seconds",
    "Unix timestamp of last analytics worker loop iteration",
)
ANALYTICS_FLUSH_DURATION = Histogram(
    "analytics_flush_duration_seconds",
    "Duration of analytics batch database flushes",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
ANALYTICS_BATCH_SIZE = Histogram(
    "analytics_batch_size",
    "Number of click events persisted per batch flush",
    buckets=(1, 10, 50, 100, 250, 500, 1000, 2500),
)

EXPIRATION_WORKER_RUNS_TOTAL = Counter(
    "expiration_worker_runs_total",
    "Total background expiration cleanup cycles executed",
)
EXPIRED_LINKS_CLEANED_TOTAL = Counter(
    "expired_links_cleaned_total",
    "Expired links deactivated or removed by the cleanup worker",
)
BACKGROUND_JOB_RUNS_TOTAL = Counter(
    "background_job_runs_total",
    "Background job execution outcomes",
    ["job", "outcome"],
)
QR_GENERATIONS_TOTAL = Counter(
    "qr_generations_total",
    "QR code renders",
    ["format", "cache"],
)
ABUSE_REPORTS_TOTAL = Counter(
    "abuse_reports_total",
    "Public abuse reports filed",
)
SECURITY_EVENTS_TOTAL = Counter(
    "security_events_total",
    "Security-relevant events (low-cardinality type label)",
    ["event_type"],
)

DB_QUERIES_TOTAL = Counter(
    "db_queries_total",
    "SQL statements executed via SQLAlchemy",
    ["operation"],
)
DB_QUERY_DURATION = Histogram(
    "db_query_duration_seconds",
    "SQL statement execution latency in seconds",
    ["operation"],
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
DB_POOL_SIZE = Gauge("db_pool_size", "Configured SQLAlchemy pool size")
DB_POOL_CHECKED_OUT = Gauge("db_pool_checked_out", "SQLAlchemy connections currently checked out")
DB_POOL_OVERFLOW = Gauge("db_pool_overflow", "Current SQLAlchemy pool overflow connections")

_local_db_query_counts: dict[str, int] = {"SELECT": 0, "INSERT": 0, "UPDATE": 0, "DELETE": 0, "OTHER": 0}


def record_db_query(statement: str) -> str:
    head = statement[:32].lstrip() if statement else ""
    prefix = head.split(None, 1)[0].upper() if head else "OTHER"
    op = prefix if prefix in ("SELECT", "INSERT", "UPDATE", "DELETE") else "OTHER"
    _local_db_query_counts[op] += 1
    DB_QUERIES_TOTAL.labels(op).inc()
    return op


def get_db_query_counts() -> dict[str, int]:
    return dict(_local_db_query_counts)


def reset_db_query_counts() -> None:
    for key in _local_db_query_counts:
        _local_db_query_counts[key] = 0


def generate_metrics_payload() -> tuple[bytes, str]:
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(), CONTENT_TYPE_LATEST
