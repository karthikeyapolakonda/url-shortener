# Resume Variants — Stub URL Shortener (`v3.0.0`)

> **Verification Boundary (Always Keep Honest):** Every metric below was measured on an **isolated single-host Windows 11 ARM64 testbed** (`SQLite 3 WAL + memory://` Redis emulation, Python `3.12.10`, Snapdragon X 8 cores / `15.61 GB` RAM). Never label these as PostgreSQL 16, Redis 7, or production-cluster traffic until `run_real_infra_validation.sh` executes on real Docker/Linux infrastructure.

---

## Variant A — Python Backend Developer (Fresher)

**Stub — Asynchronous URL Shortener Platform** | *Python 3.12, FastAPI, SQLAlchemy 2.0 Async, PostgreSQL 16, Redis 7, PgBouncer, Alembic, Pytest, Locust*
- **Architected** a layered async FastAPI backend (`routes → services → repositories → DB/cache`) with versioned `/api` and `/api/v1` endpoints, Argon2id auth, rotating refresh tokens with reuse-attack revocation, scoped SHA-256 `X-API-Key` auth, and `4` non-destructive Alembic migrations (`86` passing pytest tests, **`87.46%`** coverage).
- **Optimized** SQLAlchemy ORM and API hot paths using `cProfile` and `EXPLAIN QUERY PLAN`: replaced ORM durable-outbox inserts with pre-compiled Core `INSERT` (**`-27.6%` Python calls, `2.91×` throughput [`197.7 → 575.7 accept/s`] at `c=250`, `p95` `1,134 → 363 ms`**) and eliminated N+1 bulk writes (**`3,474 links/s`, `0.03` queries/link, `0` duplicates**).
- **Built** a pure-ASGI redirect middleware (`~43` calls/req on L1 hit vs `~944` on full FastAPI routing), achieving **`9,468 RPS` peak (`p95 = 14.2 ms`)** and **`4,708 RPS` sustained at `c=1,000` (`p95 = 399.6 ms`, `0%` errors)** on an isolated SQLite WAL / in-memory Redis testbed.
- **Engineered** a fail-closed Locust suite (`8` guard tests, secret redaction, auto-stop) that exposed a `5.3×` generator CPU ceiling (`1,789` Locust RPS vs `9,468` raw `asyncio` TCP RPS) and raised `mixed_c250` throughput **`+210.5%` (`183.5 → 569.8 RPS`, breakdown `p50` `6,400 → 27 ms`)**.

---

## Variant B — Software Development Engineer (SDE-1 / Fresher)

**Stub — Scalable URL Management & Analytics Platform** | *Python, TypeScript/Next.js, FastAPI, SQLAlchemy, PostgreSQL, Redis, Docker, GitHub Actions, Prometheus*
- **Designed and shipped** a full-stack URL shortener with custom aliases, expiration, password-protected links, cached SVG/PNG QR generation, RBAC admin moderation, keyset pagination, and formula-injection-safe CSV exports, backed by CI pipelines (`Ruff`, Alembic round-trips, secret scanning, and a dedicated PG16 + dual Redis 7 workflow).
- **Eliminated** cold-cache stampedes and mixed-workload bottlenecks by combining bounded L1 LRU+TTL caching, singleflight coalescing (**`1` DB `SELECT` across `1,000` synchronized cold requests, `0%` errors**), and `10 s` breakdown caching (**turning `mixed_c250` from auto-stopped `FAIL` at `183.5 RPS` to `PASS` at `569.8 RPS`, redirect `p95` `900 → 110 ms`**).
- **Implemented** crash-safe analytics ingestion with atomic `ON CONFLICT DO NOTHING RETURNING` deduplication (**`500/500` hard-kill recovery across fresh OS processes**), fixed a stranded outbox fallback bug in `streams` mode during failure auditing, and documented exact saturation limits (`4,708 RPS` at `c=1,000` vs `38.61%` TCP errors at `c=5,000`).
- **Delivered** full observability and reproducibility: `5` Grafana dashboards, RFC1918-restricted `/metrics`, cross-platform preflight CLI (`PASS`/`WARNING`/`FAIL`/`BLOCKED`), and **`86` backend + `8` Locust tests** (`87.46%` coverage) on a single-host SQLite WAL / in-memory Redis benchmark bed.

---

## Variant C — Backend / Distributed Systems Engineer (Fresher)

**Stub — Fault-Tolerant URL Shortener & Durable Click Pipeline** | *FastAPI, AsyncIO, PostgreSQL 16, PgBouncer, Dual Redis 7 (Cache + AOF Streams), Lua, Nginx, Locust*
- **Eliminated** cross-replica cache resurrection and stampedes via per-key singleflight (`resolve_link_singleflight`), local epoch fencing, Redis Lua `delete_and_fence` / `set_if_unfenced` (`15 s` fence TTL), and Pub/Sub invalidation—verified at **`1` DB `SELECT` per `1,000`-way cold barrier burst** (`0%` errors, waiters unblocked on L1 fill before L2 `SET`).
- **Separated** ephemeral cache (`allkeys-lru`, persistence off) from durable event ingestion (`noeviction`, AOF `everysec`) in Docker Compose (`STRICT_INFRA_MODE=true`), configuring PgBouncer transaction pooling (`NullPool`, `statement_cache_size=0`, `prepared_statement_cache_size=0`, budget `70 << 200` connections).
- **Hardened** analytics durability with Redis Streams (`XREADGROUP`, `XAUTOCLAIM`, DLQ) and PostgreSQL `analytics_outbox` (`FOR UPDATE SKIP LOCKED`), **fixing a stranded-outbox fallback bug during Streams outages** via throttled `drain_outbox_fallback_once()`, verified by **`500/500` hard-kill recovery**, `150/150` graceful drain (`in_flight=0`), and dead-socket Redis fail-open (`307`, `/health/ready = 503`).
- **Executed** reproducible concurrency & capacity engineering on a SQLite WAL / in-memory Redis testbed: sustained **`4,708 RPS` at `c=1,000` (`p95 = 399.6 ms`)**, boosted durable outbox writes **`2.91×` (`197.7 → 575.7/s`)** and mixed Locust RPS **`+210.5%` (`183.5 → 569.8 RPS`)**, and isolated a `5.3×` generator saturation artifact via dual-side `psutil` profiling.
