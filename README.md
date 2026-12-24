# Stub — Production-Grade Scalable URL Shortener Platform

## 1. Project Overview

Stub is an asynchronously engineered, modular-monolith URL management platform built with **FastAPI**, **SQLAlchemy 2.0 (async)**, **PostgreSQL 16 (`asyncpg`) + PgBouncer**, **Redis 7 (Cache + isolated AOF Streams)**, **Alembic**, **Prometheus/Grafana**, and a **Next.js (App Router)** frontend. Existing `/api/*` and frontend contracts are preserved alongside versioned `/api/v1/*` endpoints.

## 2. Features

- **Core & Advanced Links:** Base62 CSPRNG short codes (collision-safe via `UNIQUE` constraint), custom aliases, expiration, activate/deactivate, bulk create (100/tx) & bulk delete, search/filter/sort, keyset pagination, metadata (`title`, `description`, `tags`), password-protected links (Argon2id), `Idempotency-Key` retry safety, optimistic concurrency (`version` → `409`), and cached SVG/PNG QR codes (`segno`).
- **Auth, RBAC & Multi-Tenancy:** Argon2id password hashing (off-loop), access + rotating refresh tokens with **reuse-attack revocation**, logout JTI blacklist, password reset & email verification workflows, `X-API-Key` auth with rotation/revocation, RBAC (`user`/`admin`), per-user `max_links` quotas, and custom domains with ownership verification tokens.
- **Durable Click Analytics:** Dual durable ingestion (`streams` via Redis Streams + `XAUTOCLAIM`, `outbox` via ACID DB table), idempotent `event_id` deduplication, retries with exponential backoff, dead-letter queue (`analytics_dead_letters`), reconciliation endpoint (`GET /api/analytics/pipeline/reconciliation`), hourly `click_rollups` time-series, device/OS/browser/referrer breakdowns (salted `ip_hash` only — no raw IP stored), and formula-injection-safe CSV export.
- **Abuse, Security & Ops:** Public rate-limited abuse reporting, admin blocklist & audit log, suspicious URL detection (never crawls submitted URLs), atomic Lua rate limiting, body-size limit (`413`), security headers, correlation/trace IDs, slow-query logging, multiprocess Prometheus metrics, and Grafana dashboard + alerts.

## 3. Architecture & Mermaid Diagrams

Detailed docs live in [docs/](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/docs/architecture.md).

### Overall Architecture

```mermaid
flowchart TB
    Client["Clients / Browsers"] --> Nginx["Nginx 1.27 (least_conn)"]
    Nginx --> API["FastAPI API (2 replicas x 4 workers)"]
    API --> L1["L1 LRU+TTL Cache"]
    L1 -->|miss| RCache[("Redis 7 Cache (allkeys-lru)\n+ Pub/Sub Invalidation")]
    RCache -->|miss| SF["Singleflight + Core SELECT"] --> PgB["PgBouncer (transaction pool=60)"]
    API -->|"XADD"| RStreams[("Redis 7 Streams\nnoeviction + AOF everysec")]
    RStreams -->|"XREADGROUP / XAUTOCLAIM"| AW["analytics-worker (x2)"] --> PgB
    CW["cleanup-worker (leader lock)"] --> PgB
    PgB --> PG[("PostgreSQL 16 (max_connections=200)")]
    API --> Prom["Prometheus -> Grafana"]
```

### Redirect Request Lifecycle

```mermaid
sequenceDiagram
    participant U as User
    participant F as FastRedirectASGIMiddleware
    participant RL as Redis Lua Limiter
    participant S as resolve_redirect
    participant AN as Analytics (Streams/Outbox/Memory)

    U->>F: GET /{code}
    F->>RL: INCR+EXPIRE (1 RTT)
    F->>S: L1 -> L2 -> Singleflight Core DB
    alt Active & Unprotected
        S->>AN: Ingest (event_id, salted ip_hash)
        F-->>U: 307 Temporary Redirect
    else Password Protected
        F-->>U: 401 / Unlock Form
    else Expired
        F-->>U: 410 Gone
    else Missing / Inactive
        F-->>U: 404 Not Found
    end
```

### Cache Hit & Cache Miss Flow

```mermaid
flowchart LR
    Req["Lookup code"] --> L1{"L1 Hit?"}
    L1 -->|Yes| Return["Return CachedLink"]
    L1 -->|No| L2{"L2 Redis Hit?"}
    L2 -->|Yes| Fill1["Fill L1"] --> Return
    L2 -->|No| SF["Singleflight Coalescer"] --> DB[("Core SELECT")] --> Fill2["Store L1+L2 / Negative"] --> Return
```

### Analytics Processing & Failure Handling

```mermaid
flowchart LR
    Evt["ClickEvent (event_id)"] --> Ingest{"Backend"}
    Ingest -->|streams| RS["Redis Stream (noeviction, AOF)"]
    Ingest -->|outbox| OB[("analytics_outbox")]
    RS -->|"XREADGROUP + XAUTOCLAIM"| W["Worker Batch"]
    OB -->|"Pending Retry Batch"| W
    W -->|"Dedup + Core executemany\n+ click_rollups"| DB[("PostgreSQL / SQLite")]
    DB -->|Commit OK| Ack["XACK / processed"]
    W -->|Retries exhausted| DLQ[("analytics_dead_letters + DLQ Stream")]
```

### Background Job Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> AcquireLock: interval tick
    AcquireLock --> Skipped: lock held by peer
    AcquireLock --> CleanBatch: leader lock acquired
    CleanBatch --> InvalidateCaches: expired rows deactivated
    InvalidateCaches --> CleanBatch: batch full (max 10)
    InvalidateCaches --> PruneOutbox: batch < limit
    PruneOutbox --> ReleaseLock: processed rows only
    ReleaseLock --> Idle
    Skipped --> Idle
```

### Multi-Worker Deployment

```mermaid
flowchart LR
    LB["Nginx"] --> W1["Worker 1 (L1 + Pool 10+10)"]
    LB --> W2["Worker 2 (L1 + Pool 10+10)"]
    LB --> W3["Worker 3 (L1 + Pool 10+10)"]
    LB --> W4["Worker 4 (L1 + Pool 10+10)"]
    W1 & W2 & W3 & W4 --> Shared["Shared Redis Cache/PubSub + Redis Streams + PgBouncer"]
    W1 & W2 & W3 & W4 --> MP["PROMETHEUS_MULTIPROC_DIR (/metrics)"]
```

## 4. Folder Structure

- `backend/app/` — layered FastAPI app (`api/routes`, `api/dependencies`, `core`, `db`, `models`, `schemas`, `repositories`, `services`, `cache`, `middleware`, `workers`, `utils`, `monitoring`).
- `backend/alembic/versions/` — non-destructive migrations `0001` → `0004`.
- `backend/tests/` — `unit/`, `integration/` (incl. durability & error paths), `concurrency/`, `security/`, `performance/`.
- `docs/` — `architecture.md`, `system_design.md`, `database_design.md`, `caching_strategy.md`, `analytics_reliability.md`, `security_review.md`, `performance_analysis.md`, `deployment_guide.md`.
- `monitoring/` — `prometheus.yml`, `alerts.yml`, `grafana/dashboards/url_shortener.json`.
- `pgbouncer/` — `pgbouncer.ini`.
- `benchmark_audit/` — preserved independent baseline audit & historical evidence.
- `benchmark_reports/` — `baseline/`, `optimized/`, `postgres_redis/` (blocker status), `sustained_tests/`, `charts/`, `results.csv`, `comparison.md`.
- `.github/workflows/ci.yml` — lint, SQLite & PostgreSQL 16 migration checks, unit/security/integration tests, real Postgres 16 + Redis 7 service-container smoke test.
- `docker-compose.yml` & `nginx/nginx.conf` — full local production-style stack.

## 5. Quick Start & Verification

```powershell
# Local dev (SQLite WAL + memory://)
cd backend
.\.venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000 --backlog 4096

# Tests & lint (latest verified: ruff clean, 47/47 passed, 80.30% coverage)
ruff check app tests loadtest
pytest -v

# Docker Compose (requires Docker Desktop / Linux — PostgreSQL 16 + PgBouncer + Redis 7 + workers + Nginx + Prometheus + Grafana)
docker compose up --build -d
```

## 6. Verified Benchmark Highlights (Suite A — SQLite WAL + `memory://` Fallback)

> Real **PostgreSQL 16 + Redis 7** runtime benchmarks are **NOT executed on this host** (Docker/PostgreSQL/Redis are not installed). Full raw logs, window-variance disclosures, and charts are in [benchmark_reports/comparison.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_reports/comparison.md).

- **100K Durable Reconciliation:** `streams` (emulated) **`73,603/s` ingest, `15,836/s` drain**; `outbox` **`30,176/s` ingest, `12,825/s` drain** — `100,000` clicks / `100,000` events / `100,000` rollups, **`0` unexplained loss, `balanced=True`**.
- **180s Sustained Soak (`c=200`, `raw_sample=1.0`):** `0` silent drops (baseline dropped `29,464`), `2.5×` faster live drain (`~1,720 → ~4,334 events/s`), exact 3-way DB consistency (`910,164 == 910,164 == 910,164`).
- **Same-Window Weak-Workload Gains (`L1=10K`):** Cold Zipf 10K **`+37.4%`** (`882.7 → 1,212.9 RPS`), Uniform Random 100K **`+29.0%`** (`294.1 → 379.5 RPS`, `p95 1,579.7 → 1,307.0 ms`).
- **Cold-Cache Stampede (`c=200` barrier):** `2` DB `SELECT`s, `199` coalesced waiters, `200/200` valid `307` redirects.

## 7. Known Limitations

- Docker, WSL2, PostgreSQL, Redis, Nginx, and `k6` are absent on the current workstation; Suite B runs in CI (`.github/workflows/ci.yml`) or once Docker Desktop is installed.
- `git` is not installed locally (no git branch created on disk).
- Windows `uvicorn --workers > 1` hits `SelectorEventLoop` 512 FD/worker limits; Linux containers use `epoll`.
- Custom-domain ownership verification uses a constant-time token check; add live DNS TXT lookup (`dnspython`) before public multi-tenant launch.
- Country analytics reads only a configured trusted proxy header (`TRUSTED_GEO_COUNTRY_HEADER`); offline GeoIP DB integration is a future enhancement.
