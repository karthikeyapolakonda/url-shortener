# Final Project Audit — Stub URL Shortener (`v3.0.0`)

**Audit Date:** `2026-12-25` | **Base Commit:** `ccd3260` (local uncommitted Phase 11–13 improvements)  
**Scope:** Full backend (`backend/app/`), migrations (`alembic/`), CI (`.github/workflows/`), Compose (`docker-compose.yml`), load-test framework (`loadtest/locust/`), and root documentation.

---

## 1. Executive Summary

| Dimension | Rating | Notes |
|---|---|---|
| Architecture & Separation of Concerns | **Strong** | Clean `api -> services -> repositories -> db/cache` layering; pure-ASGI hot redirect bypass |
| Async Safety & Concurrency | **Strong** | Async SQLAlchemy 2.0, `NullPool` under PgBouncer, singleflight + epoch fencing, atomic Lua RL |
| Durability & Failure Recovery | **Strong (after Phase 12 fix)** | Caught & fixed stranded `analytics_outbox` fallback rows in `streams` mode |
| Security & Auth Hygiene | **Good (3 minor gaps)** | Argon2id, refresh reuse revocation, API-key scopes; chunked body-limit gap noted below |
| Documentation & CI Hygiene | **Fixed in Phase 13** | Removed stale `README.md` facts, fixed broken `ruff` path in `ci.yml`, split PG16/Redis CI workflow |
| Live Real-Infra Verification | **BLOCKED** | WSL2 & Docker Desktop absent on Windows 11 Home ARM64 (`IsAdmin=False`) |

---

## 2. Specific Code Findings (Grounded in Exact Files)

| ID | Severity | File / Area | Finding | Action Taken / Recommendation |
|---|---|---|---|---|
| **AUD-01** | **High** | `backend/app/workers/analytics_worker.py` + `analytics_service.py` | Under `ANALYTICS_BACKEND=streams` + `durable`, fallback rows written to `analytics_outbox` during Redis Streams outages were never drained automatically. | **FIXED (Phase 12):** Added `drain_outbox_fallback_once(force=False)` + regression test (`86/86` passing). |
| **AUD-02** | **Medium** | `.github/workflows/ci.yml:24` | `ruff check app tests loadtest` pointed to nonexistent `backend/loadtest` path; lacked secret scan, Compose override validation, and dedicated integration workflow. | **FIXED (Phase 13):** Fixed Ruff paths, added secret scan + Compose validation + `preflight.py --offline-only`, split PG16/Redis 7 into `.github/workflows/integration-postgres-redis.yml`. |
| **AUD-03** | **Medium** | `README.md` | Referenced stale `47/47` tests / `80.30%` coverage, wrong "git not installed" note, and non-portable `file:///C:/Users/...` local links. | **FIXED (Phase 13):** Rewritten with accurate metrics, Mermaid diagrams, and portable relative links. |
| **AUD-04** | **Medium** | `backend/app/middleware/asgi.py:57` | `BodySizeLimitASGIMiddleware` inspects `Content-Length` only; chunked requests without `Content-Length` bypass the middleware limit (Nginx `client_max_body_size 1m` protects behind proxy). | **Open (defense-in-depth):** Track cumulative received bytes inside a wrapped `receive()` callable when deployed without Nginx. |
| **AUD-05** | **Low** | `backend/app/middleware/fast_redirect.py:188-193` | Fast-path redirect omits `country=_geo_country(request)` passed by `redirect.py:79`. | **Open:** Pass configured `TRUSTED_GEO_COUNTRY_HEADER` when set if geo analytics is enabled on unprotected links. |
| **AUD-06** | **Low** | `backend/app/middleware/fast_redirect.py:55-80` vs `redirect.py:14-40` | `_NOT_FOUND_BODY` / `_EXPIRED_BODY` HTML bytes duplicated verbatim. | **Open:** Extract shared constants module only if templates evolve. |
| **AUD-07** | **Low** | `backend/app/cache/link_cache.py:592-604` | `reset_local_caches_for_tests()` does not reset `_l1_epochs`, `_l1_epoch_floor`, `_singleflight_leaders`, or `_singleflight_fenced_skips`. | **Open:** Low-impact test-helper hygiene item. |
| **AUD-08** | **Low** | `backend/app/api/dependencies/auth.py:71` | `X-API-Key` auth checks out a separate DB connection from the route's `AsyncSession`, causing 2 checkouts per authenticated call (`94.9–142.9 RPS` locally). | **Open:** Share request-scoped `AsyncSession` when profiling real PG16/PgBouncer confirms contention (never weaken instant revocation). |
| **AUD-09** | **Low** | `backend/app/services/analytics_service.py` | `get_breakdown()` TTL (`10 s`) singleflight cache is per-process, not shared across replicas. | **Open:** Promote to Redis L2 in multi-replica deployments where cross-replica consistency matters. |
| **AUD-10** | **High (Ops)** | Secret hygiene | An Upstash Redis credential was pasted earlier in conversation history (not committed in repo; secret scan returns `0` hits). | **User action required:** Rotate Upstash password and update `REDIS_CACHE_URL` on Render. |

---

## 3. Verification of Quality Pillars

- **FastAPI DI & Session Lifecycle:** `get_db`/`get_read_db` yield scoped `AsyncSession` via `async with`, guaranteeing rollback/close on exceptions.
- **PostgreSQL + PgBouncer Safety:** `get_pg_connect_args()` disables `statement_cache_size` & `prepared_statement_cache_size` and randomizes `prepared_statement_name_func`; `NullPool` avoids double-pooling under PgBouncer.
- **Cache Stampede & Resurrection Safety:** Epoch tracking locally (`_l1_epochs`) + Redis Lua `delete_and_fence` / `set_if_unfenced` blocks stale fills after delete/update; singleflight unblocks waiters once L1 fills instead of stalling on L2 `SET`.
- **Observability:** Correlation/request/trace IDs sanitized via regex (`^[A-Za-z0-9._:-]{1,64}$`), sampled access logs (`ACCESS_LOG_SAMPLE_RATE=0.01` in Compose), multiprocess Prometheus dir, 5 Grafana dashboards matching `metrics.py` verbatim.
- **Dead-code & Resource Check:** Zero background tasks leaked on shutdown (`lifespan` stops expiration worker → analytics buffer → Pub/Sub bus → Redis clients → SQLAlchemy engines in order).
