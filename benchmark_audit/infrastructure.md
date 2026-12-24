# Tested vs. Configured Infrastructure

## 1. Machine & Runtime Environment (Verified)

| Component | Verified Value |
|---|---|
| OS | Windows 11 Home Single Language (`Windows-11-10.0.26300-SP0`) |
| Architecture | ARM64 (`Snapdragon(R) X - X126100 - Qualcomm(R) Oryon(TM) CPU`) |
| CPU Cores | 8 physical / 8 logical cores, MaxClockSpeed `2956 MHz` |
| System RAM | `15.61 GB` total (`4.59 GB` available at environment check) |
| Python | `3.12.10` (`backend\.venv\Scripts\python.exe`) |
| Key Libraries | `fastapi 0.168.3`, `uvicorn 0.58.0`, `sqlalchemy 2.1.10`, `asyncpg 0.32.0`, `aiosqlite 0.22.1`, `alembic 1.20.1`, `redis 8.2.1`, `pydantic 2.14.4`, `httpx 0.29.0`, `pytest 9.2.0`, `locust 2.48.0`, `psutil 7.2.2`, `pwdlib 0.4.2` |
| Missing Daemons / Tools | `docker`, `docker-compose`, `psql`, `postgres`, `redis-server`, `redis-cli`, `memurai`, `k6`, `nginx`, `node`, `npm` (**all MISSING on PATH**) |

## 2. Architecture Comparison: Actually Tested (Suite A) vs. Configured Only (Suite B)

```mermaid
flowchart TB
    subgraph TESTED["SUITE A: ACTUALLY TESTED ON LOCALHOST (Windows 11 ARM64)"]
        direction LR
        G1["4 Generator Processes\n(audit_runner.py / load_test.py)\nSame 8-core machine"]
        G1 -->|"1:1 port shard (NO LB)\nLoopback HTTP/1.1 keep-alive"| P1["Uvicorn Proc 1 (:8051)\nProactorEventLoop\nOwn L1 + Own InMemoryRedis"]
        G1 -->|"1:1 port shard"| P2["Uvicorn Proc 2 (:8052)\nOwn L1 + Own InMemoryRedis"]
        G1 -->|"1:1 port shard"| P3["Uvicorn Proc 3 (:8053)\nOwn L1 + Own InMemoryRedis"]
        G1 -->|"1:1 port shard"| P4["Uvicorn Proc 4 (:8054)\nOwn L1 + Own InMemoryRedis"]
        P1 & P2 & P3 & P4 -->|"Shared file, busy_timeout=15s\n(no PgBouncer, no TCP DB)"| SQLITE[("Local SQLite WAL File\n(synchronous=NORMAL)\n100,000 rows")]
    end

    subgraph CONFIGURED["SUITE B: CONFIGURED IN docker-compose.yml (NOT TESTED / BLOCKED)"]
        direction LR
        EXT["External Clients / WAN / TLS"] --> NGX["Nginx 1.27 least_conn\nlimit_req 100r/s burst=200\nkeepalive 256"]
        NGX --> R1["api Replica 1\n4 Uvicorn workers (epoll)\nPool 20+30 per worker"]
        NGX --> R2["api Replica 2\n4 Uvicorn workers (epoll)\nPool 20+30 per worker"]
        R1 & R2 <-->|"TCP + Pub/Sub"| RED[("Redis 7 Alpine\n256MB allkeys-lru")]
        R1 & R2 <-->|"TCP asyncpg\n8 x 50 = 400 max conns!"| PG[("PostgreSQL 16 Alpine\nmax_connections=400\n(0 headroom!)")]
    end
```

## 3. Accurate Process Terminology

- The historical `cluster4_fast_agg` (`:8033–8036`) and `opt_cluster4_v3` (`:8011–8014`) benchmarks were **NOT** containerized Kubernetes/Docker replicas behind a load balancer. They were **4 independent single-worker Uvicorn OS processes** on localhost ports, each holding its own isolated `InMemoryRedis` (`memory://`) and L1 cache (`CACHE_PUBSUB_ENABLED=false`), sharing a single SQLite WAL file, with 4 generator shards mapped 1:1 to ports (no Nginx or reverse proxy).
- Calling them "4-replica cluster" without qualifying that setup overstates production realism.

## 4. Connection Pool & Configuration Audit Findings

| Setting | SQLite (Suite A Tested) | PostgreSQL/Docker (Suite B Configured) | Audit Finding |
|---|---|---|---|
| DB Driver | `aiosqlite 0.22.1` (file I/O thread) | `asyncpg 0.32.0` (TCP) | SQLite WAL allows concurrent readers but **single writer**; caused `16` DB lock `503`s in historical `opt_cluster4_v3` mixed workload and `493 MB` `.db-wal` growth. |
| DB Pool Size | Default `AsyncAdaptedQueuePool` (`size=5, overflow=10`; `pool_size`/`max_overflow` skipped in `session.py` for SQLite) | `pool_size=20, max_overflow=30` (**50 max/worker**) | In `docker-compose.yml`, `replicas: 2` × `WEB_CONCURRENCY=4` = **8 workers** × 50 = **400 connections**, hitting Postgres `max_connections=400` with **zero headroom** (Postgres reserves 3 superuser slots by default, leaving 397 usable). |
| Redis | `InMemoryRedis` (`memory://`, in-process Python `OrderedDict`) | `redis:7-alpine`, `REDIS_MAX_CONNECTIONS=200`, `256mb allkeys-lru` | `memory://` has zero TCP/serialization latency; Redis Pub/Sub cross-worker invalidation (`CACHE_PUBSUB_ENABLED=false` in Suite A) is **untested against a real Redis broker**. |
| Event Loop (Windows) | 1 worker uses `ProactorEventLoop`; `workers > 1` forces `SelectorEventLoop` | Linux containers use `epoll` | `SelectorEventLoop` on Windows enforces a **512 FD/worker ceiling** (`ValueError: too many file descriptors in select()`). |
| Nginx Edge Limit | Bypassed (direct loopback) | `limit_req_zone rate=100r/s burst=200 nodelay` | Any single client IP exceeding 100 RPS through Nginx gets `503` (not tested here). |
| Load Generator Co-location | Same 8-core host as server | Should run on separate client host/network | Loopback removes DNS/TLS/WAN RTT and forces server + 4 generator processes to fight over 8 ARM64 cores. |
