# Database Design — Stub URL Shortener (`v3.0.0`)

**ORM:** SQLAlchemy 2.0 async (`Mapped` / `mapped_column`) | **Target DB:** PostgreSQL 16 (`asyncpg`) + PgBouncer `1.22.1-p0` (`transaction` pooling) | **Dev/Test DB:** SQLite 3 (WAL mode, `aiosqlite`)  
**Migrations:** `backend/alembic/versions/` (`0001_initial` → `0002_scalability_indexes` → `0003_composite_active_index` → `0004_platform_upgrade`).

---

## 1. Entity-Relationship Overview

```mermaid
erDiagram
    users ||--o{ links : owns
    users ||--o{ custom_domains : registers
    users ||--o{ refresh_tokens : holds
    users ||--o{ api_keys : manages
    custom_domains ||--o{ links : hosts
    links ||--o{ click_events : records
    links ||--o{ click_rollups : aggregates
    links ||--o{ abuse_reports : receives
```

---

## 2. Core Tables, Constraints & Indexes

| Table | Key Columns & Constraints | Strategic Indexes | Access Pattern |
|---|---|---|---|
| `users` | `id PK`, `email UNIQUE`, `hashed_password` (Argon2id), `role`, `is_verified`, `max_links`, `api_quota_per_minute` | `email` | Login, quota checks, RBAC |
| `custom_domains` | `id PK`, `owner_id FK(users CASCADE)`, `domain UNIQUE`, `verification_token`, `is_verified` | `ix_custom_domains_owner`, `domain` | Tenant-scoped domain lookup |
| `links` | `id PK`, `owner_id FK`, `domain_id FK(SET NULL)`, `short_code UNIQUE`, `original_url(2048)`, `password_hash`, `idempotency_key`, `version`, `flagged_abuse`, `expires_at`, `clicks`, `is_active`, `UNIQUE(owner_id, idempotency_key)` | `ix_links_short_code`, `ix_links_owner_created_at`, `ix_links_expires_at`, `ix_links_is_active_expires_at`, `ix_links_owner_clicks`, `ix_links_owner_active` | Redirect lookup, keyset pagination, popular links, expiry sweep |
| `click_events` | `id PK`, `event_id UNIQUE`, `link_id FK(CASCADE)`, `short_code`, `occurred_at`, `ip_hash` (salted only; legacy `ip_address` nullable), `browser`, `os`, `device_type`, `referrer_domain`, `country` | `ix_click_events_link_occurred_at`, `ix_click_events_occurred_at`, `ix_click_events_link_device` | Atomic `ON CONFLICT DO NOTHING RETURNING` dedup & breakdowns |
| `click_rollups` | `id PK`, `link_id FK(CASCADE)`, `bucket_hour`, `clicks`, `unique_visitors`, `UNIQUE(link_id, bucket_hour)` | `ix_click_rollups_bucket_hour` | O(hours) dashboard time-series |
| `analytics_outbox` | `id PK`, `event_id UNIQUE`, `link_id`, `short_code`, `payload_json`, `status`, `attempts`, `next_retry_at`, `processed_at` | `ix_analytics_outbox_status_retry`, `ix_analytics_outbox_created_at` | Crash-safe fallback & `FOR UPDATE SKIP LOCKED` draining |
| `analytics_dead_letters` | `id PK`, `event_id UNIQUE`, `short_code`, `source_backend`, `payload_json`, `attempts`, `last_error`, `resolved_at` | `ix_analytics_dlq_failed_at` | Poison-pill isolation & manual inspection |
| `refresh_tokens` | `id PK`, `user_id FK(CASCADE)`, `jti UNIQUE`, `token_hash`, `expires_at`, `revoked_at` | `ix_refresh_tokens_user_id`, `jti` | Rotation & reuse-attack chain revocation |
| `password_reset_tokens` / `email_verification_tokens` | `id PK`, `user_id FK(CASCADE)`, `token_hash UNIQUE`, `expires_at`, `used_at` | `user_id`, `token_hash` | Single-use auth token flows |
| `api_keys` | `id PK`, `user_id FK(CASCADE)`, `key_prefix`, `key_hash UNIQUE`, `scopes`, `rate_limit_per_minute`, `last_used_at`, `revoked_at`, `expires_at` | `ix_api_keys_user_id`, `key_hash` | Instant revocation via Core `JOIN users` |
| `abuse_reports` | `id PK`, `link_id FK(SET NULL)`, `short_code`, `reporter_ip_hash`, `reason`, `status`, `resolved_by` | `ix_abuse_reports_status_created`, `short_code` | Public reporting & admin moderation |
| `blocked_domains` | `id PK`, `domain UNIQUE`, `reason`, `created_by FK(SET NULL)` | `domain` | Batched `IN (...)` create/bulk-create block checks |
| `audit_logs` | `id PK`, `actor_user_id`, `action`, `resource_type`, `resource_id`, `metadata_json`, `request_id` | `ix_audit_logs_created_at`, `action` | Security & admin traceability |

---

## 3. Connection Pooling & PgBouncer Compatibility

- **Direct PG16 (`DB_USE_PGBOUNCER=false`):** SQLAlchemy `QueuePool` (`pool_size`, `max_overflow`, `pool_timeout`, `pool_recycle`, `pool_pre_ping`).
- **PgBouncer Transaction Mode (`DB_USE_PGBOUNCER=true`, `DB_USE_NULL_POOL=true`):** Disables both `statement_cache_size=0` and `prepared_statement_cache_size=0`, randomizes `prepared_statement_name_func`, and uses `NullPool` so backend reuse never raises `DuplicatePreparedStatementError`.
- **Pool Budget (`docker-compose.yml`):** PgBouncer `DEFAULT_POOL_SIZE=60 + RESERVE_POOL_SIZE=10 = 70 << postgres max_connections=200`.

---

## 4. Query-Plan Evidence (SQLite Verified vs PostgreSQL Pending)

Verified SQLite plans ([reliability_results.json](benchmark_reports/reliability/reliability_results.json)):
- Redirect lookup: `SEARCH links USING INDEX ix_links_short_code (short_code=?)`
- Keyset pagination: `SEARCH links USING INDEX ix_links_owner_created_at (owner_id=? AND created_at<?)`
- Popular links / overview: `COVERING INDEX ix_links_owner_clicks`
- Outbox pending claim: `SEARCH analytics_outbox USING INDEX ix_analytics_outbox_status_retry`
- API-key lookup: `SEARCH ak USING sqlite_autoindex_api_keys_1 (key_hash=?)` + PK lookup `users`
- **PostgreSQL 16 `EXPLAIN (ANALYZE, BUFFERS)`:** **`BLOCKED`** locally (wired into `run_real_infra_validation.sh` Step 7b).
