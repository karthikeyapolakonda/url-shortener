# Architecture Overview

Stub is a modular-monolith URL management and redirection platform designed around strict separation of concerns (`API -> Service -> Repository -> DB / Cache / Streams`), ultra-low-overhead ASGI redirects, crash-safe click analytics, and clean multi-worker horizontal scaling.

## System Architecture

```mermaid
flowchart TB
    Client["Browsers / API Clients"] --> Nginx["Nginx 1.27 LB (least_conn, keepalive 256)"]
    Nginx --> API1["FastAPI API Replica 1 (4 Uvicorn workers)"]
    Nginx --> API2["FastAPI API Replica 2 (4 Uvicorn workers)"]

    subgraph API["Inside Each FastAPI Worker"]
        FR["FastRedirectASGIMiddleware (pure ASGI)"]
        RL["RateLimiter (Atomic Redis Lua)"]
        L1["L1 LRU+TTL Cache"]
        SF["Singleflight Coalescer"]
        Core["Compiled SQLAlchemy Core Read"]
        Auth["JWT Rotation / X-API-Key / RBAC"]
    end

    API1 & API2 --> RL
    API1 & API2 --> L1
    L1 -->|miss| RedisCache[("Redis 7 Cache (allkeys-lru)\n+ Pub/Sub L1 Invalidation")]
    RedisCache -->|miss| SF --> Core --> PgB["PgBouncer (transaction pool)\nmax_client=500, pool=60"]
    API1 & API2 -->|"XADD stream:v1:clicks"| RedisStreams[("Redis 7 Streams\nnoeviction + AOF everysec")]
    RedisStreams -->|"XREADGROUP / XAUTOCLAIM"| AW["Dedicated analytics-worker (2 replicas)"]
    AW -->|"Idempotent batch commit -> XACK"| PgB
    CW["cleanup-worker (Redis leader lock)"] --> PgB
    PgB --> PG[("PostgreSQL 16 (max_connections=200)")]
    API1 & API2 --> Prom["Prometheus (multiprocess) -> Grafana"]
```

## Why Modular Monolith (Not Microservices)

- **Single deployable codebase** shares typed Pydantic schemas, SQLAlchemy models, repository transactions, and observability hooks with zero internal RPC latency.
- **Independent scaling where it actually matters:** `analytics-worker` and `cleanup-worker` run as separate OS processes/containers reading Redis Streams and PostgreSQL via PgBouncer — isolating background write spikes from HTTP redirect workers without introducing Kafka, Celery, or service meshes.
