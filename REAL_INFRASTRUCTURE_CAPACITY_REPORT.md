# Real Infrastructure Capacity Report — Stub URL Shortener (`v3.0.0`)

**Date:** `2026-12-25` | **Real PG16 + Redis 7 + PgBouncer + Nginx Status:** **`BLOCKED`** (WSL2 & Docker Desktop missing)

---

## 1. Real-Infrastructure Measurements (Pending Execution)

| Metric | PostgreSQL 16 / Dual Redis 7 / PgBouncer / Nginx | Status |
|---|---|---|
| Actual RPS (`100` → `10,000` VUs) | — | **BLOCKED** |
| `p50` / `p95` / `p99` latency | — | **BLOCKED** |
| `EXPLAIN (ANALYZE, BUFFERS)` (100K URLs) | — | **BLOCKED** |
| PgBouncer `SHOW POOLS;` (`cl_waiting`, `sv_active`) | — | **BLOCKED** |
| Redis 7 `cache` hit ratio & eviction count | — | **BLOCKED** |
| Redis 7 `streams` AOF latency & `XPENDING` depth | — | **BLOCKED** |
| Actual saturation point (multi-replica Linux) | — | **NOT RUN** |

---

## 2. Verified Non-PostgreSQL Baseline Reference (`SQLite 3 WAL + memory://`, Single Host)

*Do **not** extrapolate these figures to PostgreSQL 16 or multi-replica Docker.*

| Workload | Concurrency | RPS / Throughput | `p95` | Errors | Classification |
|---|---:|---:|---:|---:|---|
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `100` | `9,467.6 RPS` | `14.24 ms` | `0.0%` | **PASS** *(SQLite/`memory://`)* |
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `1,000` | `4,707.8 RPS` | `399.58 ms` | `0.0%` | **PASS** *(SQLite/`memory://`)* |
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `2,000` | `4,573.3 RPS` | `623.01 ms` | `0.0%` | **WARNING** *(`p95 > 500 ms`)* |
| Hot L1 Redirect (`asyncio` TCP, `1w`) | `5,000` | `4,488.3 RPS` | `428.18 ms` | `38.61%` | **FAIL** *(accept-queue saturation)* |
| Cold-cache 1-key stampede (barrier) | `100–1,000` | `2,983–6,504 RPS` | `26.2–91.8 ms` | `0.0%` | **PASS** *(`1` DB `SELECT`)* |
| Cold distinct Redirect (`1w`) | `100` | `1,676.8 RPS` | `201.33 ms` | `0.0%` | **PASS** *(SQLite)* |
| Bulk-100 Link Create (`c=1`) | `1` | `3,474.2 links/s` | `30.11 ms` | `0.0%` | **PASS** *(`0.03` q/link)* |
| Durable Outbox (`Exp 4`, `c=250`) | `250` | `575.7 accept/s` | `363.42 ms` | `0.0%` | **PASS** *(`2.91×` baseline)* |
| Locust `mixed` (`106K` events, `Exp 2`) | `250` | `569.80 RPS` | `110 ms` *(redir)* | `0.0%` | **PASS** *(`+210.5%` vs baseline)* |

---

## 3. Host Headroom Observation (Phase 12 → 14)

Live probes measured free host RAM declining across sessions on this `15.61 GB` Windows 11 ARM64 laptop: **`4.12 GB` (Phase 12) → `3.78 GB` (Phase 13) → `3.55 GB` (Phase 14)**. See [`phase14_ram_headroom.svg`](benchmark_reports/phase14_execution/charts/phase14_ram_headroom.svg). Close heavy desktop applications or run on a dedicated Linux VM before activating the full Compose stack.
