# Analytics Reliability & Zero-Silent-Loss Pipeline

## Root Cause Found in Audit

During the independent 180s soak test (`c=200`, `~3,010 ok_rps`, `ANALYTICS_RAW_EVENT_SAMPLE_RATE=1.0`), the legacy in-memory queue drained SQLite raw `click_events` at only `~1,720 events/s` because of:
1. Redundant `SELECT id FROM links WHERE id IN (...)` on every batch flush.
2. Small fixed batch size (`500`) under sustained backlog.
3. Silent `QueueFull` event drops (`29,464` dropped, `86,000` stuck unflushed, `+50.2 MB` RSS growth).
4. Zero durability on process crash / SIGKILL.

## Chosen Architecture: Dual Durable Backends + Idempotent Reconciliation

Comparing Redis Streams vs. PostgreSQL transactional outbox:

| Criterion | Redis Streams (`ANALYTICS_BACKEND=streams`) | Transactional Outbox (`ANALYTICS_BACKEND=outbox`) |
|---|---|---|
| Durability | High with `appendonly yes`, `appendfsync everysec`, `noeviction` (≤1s crash window without replication) | Highest (ACID committed to PostgreSQL/SQLite before HTTP returns) |
| Write overhead on redirect | Very low (~0.1–0.3 ms `XADD`) | Higher (1 DB `INSERT` per redirect) |
| Crash recovery | `XAUTOCLAIM` reclaims unacked PEL entries from dead consumers | Worker queries `status='pending'` rows on restart |
| Best fit | Production Docker Compose (`redis-streams` isolated from `redis-cache`) | Zero-Redis deployments & strict ACID event retention |

```mermaid
flowchart LR
    Redir["Redirect Event (event_id, salted ip_hash)"] -->|"streams"| RS["Redis Stream (stream:v1:clicks)\nnoeviction + AOF everysec"]
    Redir -->|"outbox"| OB[("analytics_outbox\n(status='pending')")]
    RS -->|"XREADGROUP + XAUTOCLAIM"| Worker["Analytics Worker"]
    OB -->|"Due retry batch"| Worker
    Worker -->|"Dedup event_id + Core executemany\n+ click_rollups upsert"| DB[("PostgreSQL / SQLite")]
    DB -->|"Commit OK"| ACK["XACK / mark 'processed'"]
    Worker -->|"Max retries exhausted"| DLQ[("analytics_dead_letters\n+ stream:v1:clicks:dlq")]
```

## Key Guarantees & Policies

- **`ANALYTICS_DELIVERY_POLICY=durable`:** Never silently drops events. If durable ingestion fails or memory queue is full, the event is either routed to the `analytics_outbox` fallback (from `streams`) or explicitly counted as `rejected_total` (`analytics_events_rejected_total`).
- **Idempotency:** Unique `event_id` on `click_events`, `analytics_outbox`, and `analytics_dead_letters` ensures replays and `XAUTOCLAIM` recoveries never double-count `links.clicks` or `click_rollups`.
- **Happy-path flush optimization:** Eliminates per-batch `filter_existing_link_ids` `SELECT` (falls back only on FK `IntegrityError`), uses Core `Table` `insert(ClickEvent.__table__)`, and scales batches adaptively up to `ANALYTICS_ADAPTIVE_BATCH_MAX` (`2,000`).
- **Reconciliation invariant (`GET /api/analytics/pipeline/reconciliation`):**

$$
\text{accepted} = \text{persisted} + \text{deduplicated} + \text{rejected} + \text{dropped} + \text{dead\_lettered} + \text{pending}
$$

- **Safe retention:** `cleanup_processed_outbox()` deletes **only** `status='processed'` rows older than `ANALYTICS_OUTBOX_RETENTION_HOURS` — never unprocessed or dead-lettered rows.
