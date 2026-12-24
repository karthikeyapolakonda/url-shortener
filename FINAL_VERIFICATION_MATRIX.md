# Final Verification Matrix

Allowed statuses: `PASSED`, `FAILED`, `BLOCKED`, `NOT RUN`.  
Host: Windows 11 Home Build `26300`, ARM64 (`Snapdragon(R) X - X126100`, 8 logical cores, `15.61 GB` RAM), Python `3.12.10`.  
Local blockers: `docker`, `wsl`, `psql`, `postgres`, `redis-server`, `pgbouncer`, `nginx`, `k6`, `locust` are **not installed**.

| Test | Environment | Result | Evidence | Remaining limitation |
|---|---|---|---|---|
| Ruff static lint (`ruff check app tests loadtest`) | Local `.venv` | **PASSED** | `All checks passed!` | None |
| Python bytecode compile (`python -m compileall -q app tests`) | Local `.venv` | **PASSED** | Exit code `0` | None |
| Backend Pytest + coverage (`pytest -q`) | Local SQLite WAL + `memory://` | **PASSED** | **`80 passed in 35.33s`**, coverage **`87.65%`** (`4,705` stmts, `581` missed; threshold `80%`) | Uses SQLite & `InMemoryRedis`, not live PG/Redis |
| Alembic migration graph (`alembic heads` + upgrade on temp DB) | Local SQLite | **PASSED** | Single head `20261221_0004 (head)`; clean `upgrade head` in benchmark | Live PostgreSQL 16 migration run blocked |
| Docker Compose, Prometheus, Alerts, Grafana YAML & pool math | Static Python `yaml`/`json` check | **PASSED** | 15 services valid; 4 Prom jobs; 5 dashboards; `pgb_max_pg=70 / pg_max=200` | Static validation only — containers not started |
| Frontend TypeScript (`npx.cmd tsc --noEmit`) | Portable Node `v26.15.1` ARM64 | **PASSED** | Exit code `0` (0 type errors) | None |
| Frontend production build (`npm.cmd run build`) | Next.js `16.2.9` Turbopack | **PASSED** | Compiled `6.8s`, TS `4.7s`, `9/9` static routes generated, exit code `0` | Deprecation warning: `middleware` → `proxy` |
| True 500-way cold-cache stampede (1 brand-new key, `CACHE_PREWARM_LIMIT=0`, TCP barrier) | Isolated localhost Uvicorn (1w), SQLite WAL, `memory://` | **PASSED** | `500/500` `HTTP 307`, `0` bad loc / TCP err, **`1` DB `SELECT`**, **`499` coalesced waiters**, `l1_miss=500`, `l1_hit=0`, `5,530.4 RPS`, `p50=52.82ms`, `p95=60.44ms`, `PID 11004` (`83.1%` CPU, `133.0 MB` RSS) | Single worker; L2 is `memory://`, not Redis 7 |
| 500 distinct cold keys & 10 cold keys (`c=500`) | Isolated localhost Uvicorn (1w), SQLite WAL, `memory://` | **PASSED** | Distinct: `500` SELECTs, `512.0 RPS`, `0` err. 10-key: `10` SELECTs, `490` coalesced, `2,812.0 RPS`, `0` err | SQLite WAL, not PostgreSQL 16 |
| Hot-cache TCP 3-trial sweep (`c=100, 500, 1000, 2000`; `60,000` reqs) | Isolated localhost Uvicorn (1w), SQLite WAL, `memory://` | **PASSED** | Median RPS: `4,307.1` / `5,015.3` / `4,865.0` / `4,697.2`; `0` TCP err, `0` bad loc, `0` SELECTs; real child worker `92–104%` CPU, `143–323 MB` RSS | Single worker saturates 1 core; RSS climbs in `memory` analytics mode |
| Mixed 80/20 hot/cold (`c=500`, `1,000` reqs) | Isolated localhost Uvicorn (1w), SQLite WAL, `memory://` | **PASSED** | `2,846.0 RPS`, `165` SELECTs, `p50=33.57ms`, `p95=156.64ms`, `0` err | Single trial; SQLite WAL |
| Auth API (`GET /api/auth/me`, 500 reqs, `c=50`), single create (`200`), bulk create (`5×100`) | Isolated localhost Uvicorn (1w), SQLite WAL, `memory://` | **PASSED** | Auth: `243.6 RPS`, `0` err; Single: `89.3 RPS`, `0` err; Bulk: `1,608.7 links/s`, **`15` DB queries**, `0` err | Single trial; SQLite WAL |
| HTTP rate-limiting enforcement (`limit=500`, `1,000` reqs, `c=200`) | Isolated localhost Uvicorn (1w), `memory://` | **PASSED** | **`307: 500`, `429: 500`**, `0` TCP err, `5,893.4 RPS`, `p95=38.84ms` | Single process; not multi-process Redis 7 |
| Hard-kill (`proc.kill()`) crash recovery (`ANALYTICS_BACKEND=outbox`) | Isolated localhost Uvicorn → `proc.kill()` → new Python process | **PASSED** | `accepted=500`, `pending_after_kill=500`, `clicks_after_kill=0`, `flushed_by_new_process=500`, `clicks_after_recovery=500`, `raw_events=500`, `pending=0` | SQLite WAL on disk, not PostgreSQL 16 |
| Deterministic cache resurrection & L2→L1 fencing tests | Pytest + `InMemoryRedis` + SQLite | **PASSED** | `test_stale_cache_resurrection_fenced_on_delete_and_l2_fill` (local epoch + Redis fence key + pure delete-on-write update) | Cross-replica Pub/Sub exercised in unit/mock, not multi-container |
| Streams missing-payload DLQ, partial retry slice & commit-before-`XACK` replay | Pytest + `InMemoryRedis` + SQLite | **PASSED** | `test_streams_missing_payload_dlq_and_partial_retry_accounting`, `test_streams_crash_after_db_commit_before_xack_is_idempotent` | Emulated Streams, not real Redis 7 AOF |
| Concurrent refresh-token rotation & password-reset replay | Pytest + SQLite WAL | **PASSED** | Refresh `[200, 401]` + sibling revoked; Reset `[200, 400]` | SQLite WAL, not PostgreSQL 16 row locks |
| Security regression suite (`XFF` spoofing, `X-Request-Id` JSON injection, pw-link expiry/rate limit, reset rate limit, API-key scopes/rate limit/no-escalation, metadata/backslash URLs) | Pytest (`tests/security/test_audit_regressions.py`) | **PASSED** | `6/6` passed inside `80/80` suite | Domain verify token still passed via query string |
| Live Upstash Redis TLS `RedisGateway` smoke test (earlier this session) | Live Upstash Redis `8.4.0` (`rediss://`) | **PASSED** | `PING` warm `20.8–21.4 ms`, `SET`/`GET`/`EXISTS`, pipeline `set_many`/`delete_many`, Lua `increment`, `acquire_lock`/`release_lock`, `pfadd`/`pfcount`, cleanup OK | Smoke test only (not multi-process load test) |
| Live Render `/health/live` & `/health/ready` (earlier this session) | Render Free + Neon + Upstash TLS | **PASSED** | Both `HTTP 200`; `database=ok`, `redis_cache=ok`, `redis_streams=not_used`, `analytics=ok` | Cross-region Render↔Neon RTT `~120–180 ms`; new audit commit not yet deployed |
| Live PostgreSQL 16 concurrency (`1,000` writes, `FOR UPDATE SKIP LOCKED` multi-worker, `EXPLAIN ANALYZE`, PG restart) | Requires Docker / PostgreSQL 16 | **BLOCKED** | Not executed — `docker`, `wsl`, `psql`, `postgres` missing on host | Provision Linux/Docker or Oracle VM to execute |
| Live Redis 7 multi-process rate limiting & AOF crash/restart | Requires Docker / Redis 7 | **BLOCKED** | Not executed — `docker`, `wsl`, `redis-server` missing on host | Provision Linux/Docker or Oracle VM to execute |
| Full Docker Compose stack (`PgBouncer` + `Nginx` + `2× api` + `2× analytics-worker` + `Prometheus`/`Grafana`) | Requires Docker Compose | **BLOCKED** | Static YAML validation PASSED; runtime startup blocked | Docker not installed on host |
| Sustained 15–30 min soak test & Locust/k6 multi-worker scaling efficiency | Requires Linux / Docker + `k6`/`locust` | **NOT RUN** | `k6`/`locust` not installed; Docker stack blocked | Run on Linux VM after `docker compose up -d` |
| Dependency CVE audit (`pip-audit` / `trivy`) | Not installed locally | **NOT RUN** | Tooling unavailable | Add `pip-audit` / `trivy` in CI |

---

## Reproducible Commands for Blocked Tests (Once Docker Is Available)

```bash
docker compose up -d --build
docker compose logs migrate
curl -fsS http://127.0.0.1:8000/health/ready
DATABASE_URL=postgresql+asyncpg://postgres:<PW>@127.0.0.1:6432/url_shortener \
  REDIS_CACHE_URL=redis://127.0.0.1:6379/0 \
  REDIS_STREAMS_URL=redis://127.0.0.1:6380/0 \
  python benchmark_reports/postgres_redis/validate_real_infra.py
```
