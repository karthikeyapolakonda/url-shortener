# Stub — High-Performance URL Shortener Platform (`v3.0.0`)

An asynchronously engineered, modular-monolith URL management platform built with **FastAPI**, **SQLAlchemy 2.0 (async)**, **PostgreSQL 16 (`asyncpg`) + PgBouncer**, **dual Redis 7 (Cache + AOF Streams)**, **Alembic**, **Prometheus/Grafana**, **Locust**, and **Next.js**.

> **Honesty & Validation Scope:** All live **throughput/latency numbers in Section 15** were measured on an **isolated single-host Windows 11 ARM64 testbed** (`SQLite 3 WAL + memory://` Redis emulation). Live multi-container **PostgreSQL 16 / Redis 7 / PgBouncer / Nginx / distributed Locust** benchmarks remain **`BLOCKED`** locally (no WSL2/Docker installed) and are **not** claimed as production-validated yet. Run `python benchmark_reports/real_infra_phase11/preflight.py` and `run_real_infra_validation.sh` on Docker/Linux to reproduce real-infrastructure benchmarks.

---

## 1. Project Overview & 2. Problem Statement

Naive URL shorteners hit the database on every redirect, crumble under cold-key cache stampedes, silently drop click analytics under load, double-count retries across workers, and mix ephemeral cache evictions with durable event queues. **Stub** solves these problems cleanly inside a modular monolith with measurable benchmarks, explicit failure isolation, and reproducible load-testing guardrails.

---

## 3. Architecture Diagram

```mermaid
flowchart TB
    Client["Clients / Browsers / APIs"] --> Nginx["Nginx 1.27 (least_conn)"]
    Nginx --> API["FastAPI (2 replicas x 4 workers)\nFastRedirectASGI + L1 LRU"]
    API --> L1["L1 LRU+TTL (50K)"]
    L1 -->|miss| RC[("Redis 7 Cache\nallkeys-lru + Pub/Sub")]
    RC -->|miss| SF["Singleflight + Core SELECT"] --> PgB["PgBouncer 1.22.1\ntransaction pool=60"]
    API -->|"XADD"| RS[("Redis 7 Streams\nnoeviction + AOF everysec")]
    API -.->|"Outbox fallback"| PgB
    RS -->|"XREADGROUP / XAUTOCLAIM"| AW["analytics-worker x2\n+ outbox fallback drain"] --> PgB
    CW["cleanup-worker (leader lock)"] --> PgB
    PgB --> PG[("PostgreSQL 16\nmax_connections=200")]
    API & PG & RC & RS --> Prom["Prometheus -> Grafana"]
```

SVG diagram: [`benchmark_reports/phase13_portfolio/diagrams/architecture_overview.svg`](benchmark_reports/phase13_portfolio/diagrams/architecture_overview.svg)

---

## 4. Technology Stack

- **Backend:** Python `3.12+`, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy `2.0+` async, `asyncpg`, Alembic, Argon2id (`pwdlib`), PyJWT, `segno`, `structlog`, `prometheus-client`.
- **Data / Edge (Compose):** PostgreSQL `16-alpine`, PgBouncer `1.22.1-p0`, Redis `7-alpine` (×2 isolated roles), Nginx `1.27-alpine`, Prometheus `v2.54.1`, Grafana `11.2.0`.
- **Testing & Load:** Pytest + coverage (`>= 80%` gate), HTTPX, Locust `2.x` (`loadtest/locust/`), Ruff, GitHub Actions CI + dedicated PG16/Redis 7 integration workflow.
- **Frontend:** Next.js (App Router, TypeScript).

---

## 5. System Design & 6. Database Schema

Clean layering: `API routes -> Services -> Repositories -> DB / Cache`. Routes stay thin; both `/api/*` and `/api/v1/*` are mounted. See [COMPLETE_ARCHITECTURE_GUIDE.md](COMPLETE_ARCHITECTURE_GUIDE.md) and [DATABASE_DESIGN.md](DATABASE_DESIGN.md).

Core tables (`4` Alembic revisions `0001` → `0004`): `users`, `custom_domains`, `links`, `click_events`, `click_rollups`, `analytics_outbox`, `analytics_dead_letters`, `refresh_tokens`, `password_reset_tokens`, `email_verification_tokens`, `api_keys`, `abuse_reports`, `blocked_domains`, `audit_logs`.

---

## 7. Request Lifecycle & 8. Caching Architecture

```mermaid
sequenceDiagram
    participant U as Client
    participant F as FastRedirectASGIMiddleware
    participant RL as Redis Lua Limiter
    participant C as L1 -> L2 -> Singleflight
    participant AN as Analytics (Streams/Outbox)

    U->>F: GET /{code}
    F->>RL: Atomic INCR+EXPIRE (1 RTT, fail-open)
    F->>C: L1 LRU -> Redis L2 -> Singleflight Core SELECT
    alt Active & unprotected
        C->>AN: Ingest (event_id, salted ip_hash)
        F-->>U: 307 Temporary Redirect
    else Password-protected
        F-->>U: Fall through to FastAPI (401 unlock form)
    else Expired / Missing
        F-->>U: 410 Gone / 404 Not Found
    end
```

- **Stampede protection:** Per-key singleflight (`resolve_link_singleflight`) collapses concurrent cold misses into **1** DB `SELECT` and unblocks waiters once L1 fills.
- **Stale-resurrection fencing:** Writes bump local epoch (`_l1_epochs`) + execute Redis Lua `delete_and_fence` (`url:v1:fence:{code}`, `15s` TTL) + publish Pub/Sub evictions; cold fills call `set_if_unfenced`.

---

## 9. Analytics Pipeline & 10. Transactional Outbox

Three explicit modes (`ANALYTICS_BACKEND=streams | outbox | memory`):
- **`streams`:** Redis Stream (`noeviction` + AOF `everysec`) → consumer groups (`XREADGROUP`) → idempotent DB commit (`ON CONFLICT DO NOTHING RETURNING`) → `XACK` only after commit, plus `XAUTOCLAIM` recovery & DLQ.
- **`outbox` / fallback:** ACID `analytics_outbox` table drained via PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED`.
- **Phase 12 reliability fix:** `analytics_worker.py` and `_run_loop()` now automatically run `drain_outbox_fallback_once()` even while `ANALYTICS_BACKEND=streams`, so fallback rows written during a Redis Streams outage never strand.

---

## 11. Reliability Mechanisms & 12. Security Features

- **Reliability:** Dead-Redis circuit breaker (`307` fail-open, `/health/ready=503`, `/health/live=200`), `STRICT_INFRA_MODE=true`, graceful shutdown drain, leader-locked expiration worker, `analytics_dead_letters`.
- **Security:** Argon2id password hashing, rotating refresh tokens with reuse-attack chain revocation, logout JTI blacklist, scoped SHA-256 `X-API-Key` auth with instant revocation, rightmost trusted `X-Forwarded-For` IP extraction, formula-injection-safe CSV export, regex-sanitized `X-Request-ID`, CSP/HSTS/XFO/nosniff headers, salted `ip_hash` only (no raw IPs stored).

---

## 13. Performance Optimization Experiments

See [PERFORMANCE_ENGINEERING_GUIDE.md](PERFORMANCE_ENGINEERING_GUIDE.md):
- **Fast-path ASGI middleware:** Reduced hot redirect overhead from ~944 to `~43.2` Python calls/req.
- **Exp 1 + Exp 4 (Outbox Core `INSERT` + pre-compiled `bindparam`):** Cut Python calls **`-27.6%`** (`603K → 437K` / 300 events), lifted `c=250` throughput **`2.91×`** (`197.7 → 575.7 accept/s`), and reduced `p95` **`-68.0%`** (`1,133.9 → 363.4 ms`).
- **Exp 2 (Breakdown LRU+TTL `10 s` + singleflight):** Turned `mixed_c250` from auto-stopped `FAIL` (`183.5 RPS`) to **`PASS 569.8 RPS` (`+210.5%`)**, cutting breakdown `p50` `6,400 → 27 ms` (`-99.6%`).
- **Exp 3 (`X-API-Key` Core `JOIN`):** Preserved 100% instant revocation (`c=50` med `121.5 RPS`).

---

## 14. Benchmark Methodology & 15. Verified Benchmark Results

Chart: [`benchmark_reports/phase13_portfolio/diagrams/verified_benchmarks_summary.svg`](benchmark_reports/phase13_portfolio/diagrams/verified_benchmarks_summary.svg)

| Workload *(SQLite WAL + `memory://`, Win 11 ARM64)* | Concurrency | RPS / Rate | `p95` | Errors | Notes |
|---|---:|---:|---:|---:|---|
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `100` | **`9,467.6`** | `14.24 ms` | `0.0%` | 3-trial median, 0 DB SELECTs |
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `1,000` | **`4,707.8`** | `399.58 ms` | `0.0%` | Sustainable (`p95 < 500 ms`) |
| Hot L1 Redirect (`asyncio` TCP, `2p`) | `1,000` | **`8,707.3`** | `173.50 ms` | `0.0%` | `memory://` per-process caveat |
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `5,000` | `4,488.3` | `428.18 ms` | `38.61%` | Saturated (`1,139/5,000` sockets) |
| Cold-cache 1-key stampede (barrier) | `100–1,000` | `2,983–6,504` | `26–92 ms` | `0.0%` | **`1` DB `SELECT` at every tier** |
| Bulk-100 Link Creation | `1` | **`3,474.2 links/s`** | `30.11 ms` | `0.0%` | `0.03` queries/link, `0` dupes |
| Locust `anonymous` (`gevent` cap) | `100` | `1,788.5` | `49.0 ms` | `0.0%` | `85–91%` **gen CPU** (`41.5%` server) |
| Locust `mixed` (`106K` events, after Exp 2) | `250` | **`569.8`** | `110 ms` *(redir)* | `0.0%` | `+210.5%` vs `183.5` `FAIL` baseline |
| Durable Outbox Hard-Kill Recovery | — | `500/500` | — | `0.0%` | Recovered in fresh OS process |
| `5m` Sustained (`memory` backend) | `50` | `1,454–1,529` | `28.3–35.9 ms` | `0.0%` | `WARNING`: RSS `160→318 MB` (mmap) |

---

## 16. Infrastructure Limitations

- Live PostgreSQL 16, Redis 7, PgBouncer, Nginx, distributed Locust (`100–10,000` VUs), and `15m`/`30m`/`60m` soaks are **`BLOCKED`** on the current Windows 11 Home ARM64 machine (no WSL2/Docker installed; `4.12 GB` free RAM at probe).
- Raw `asyncio` benchmarks ran single-host; separate load-generator VMs are required for `2,500–10,000` VUs.

---

## 17. Installation, 18. API Docs & 19. Testing Instructions

- Setup, Docker Compose, migrations, Locust, fault injection, cleanup: [REPRODUCIBILITY_GUIDE.md](REPRODUCIBILITY_GUIDE.md)
- Complete endpoint reference (`/api` & `/api/v1`): [API_DOCUMENTATION.md](API_DOCUMENTATION.md)
- Verified test suite: **`86 passed` (`87.46%` coverage)** in `backend/`, **`8 passed`** in `loadtest/locust/tests/`, Ruff clean, CI + dedicated PG16/Redis 7 workflow (`.github/workflows/integration-postgres-redis.yml`).
- Portfolio extras: [FINAL_PROJECT_AUDIT.md](FINAL_PROJECT_AUDIT.md), [RESUME_VARIANTS.md](RESUME_VARIANTS.md), [INTERVIEW_PREPARATION.md](INTERVIEW_PREPARATION.md), [PRODUCTION_READINESS_CHECKLIST.md](PRODUCTION_READINESS_CHECKLIST.md).

---

## 20. Future Improvements

1. Execute `run_real_infra_validation.sh` on real PostgreSQL 16 + dual Redis 7 + PgBouncer + Nginx (WSL2/Docker or Linux VM) and publish live `EXPLAIN (ANALYZE, BUFFERS)` + `SHOW POOLS;` results.
2. Promote `AnalyticsService.get_breakdown()` TTL cache to Redis L2 for cross-replica consistency.
3. Wrap `receive()` in `BodySizeLimitASGIMiddleware` for chunked transfer protection without Nginx.
4. Share the request-scoped `AsyncSession` in `X-API-Key` authentication (keeping instant revocation) and add live DNS TXT verification for custom domains.
