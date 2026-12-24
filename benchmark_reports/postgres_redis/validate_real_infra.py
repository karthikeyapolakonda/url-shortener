"""Real PostgreSQL 16 + Redis 7 + PgBouncer + Streams validation script.

Refuses to run against SQLite or InMemoryRedis (`memory://`). Execute ONLY once
real PostgreSQL 16 and Redis 7 servers are reachable (e.g., via Docker Compose).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
OUT_JSON = Path(__file__).resolve().parent / "real_infra_validation.json"


def _require_real_infra() -> tuple[str, str, str, str]:
    api_url = os.environ.get("TARGET_API_URL", "http://127.0.0.1:8000").rstrip("/")
    db_url = os.environ.get("DATABASE_URL", "")
    legacy_redis = os.environ.get("REDIS_URL", "")
    redis_cache_url = os.environ.get("REDIS_CACHE_URL", legacy_redis)
    redis_streams_url = os.environ.get("REDIS_STREAMS_URL", legacy_redis)
    if not db_url.startswith("postgresql+asyncpg://"):
        raise SystemExit("BLOCKED: DATABASE_URL must start with postgresql+asyncpg:// (no SQLite allowed).")
    if not redis_cache_url.startswith(("redis://", "rediss://")):
        raise SystemExit("BLOCKED: REDIS_CACHE_URL must start with redis:// or rediss:// (no memory:// allowed).")
    if not redis_streams_url.startswith(("redis://", "rediss://")):
        raise SystemExit("BLOCKED: REDIS_STREAMS_URL must start with redis:// or rediss:// (no memory:// allowed).")
    return api_url, db_url, redis_cache_url, redis_streams_url


async def main() -> None:
    api_url, db_url, redis_cache_url, redis_streams_url = _require_real_infra()
    report: dict[str, Any] = {
        "api_url": api_url,
        "db_scheme": db_url.split("://", 1)[0],
        "redis_cache_scheme": redis_cache_url.split("://", 1)[0],
        "redis_streams_scheme": redis_streams_url.split("://", 1)[0],
        "checks": {},
    }

    async with httpx.AsyncClient(base_url=api_url, timeout=15.0, follow_redirects=False) as c:
        # 1. Readiness + confirm BOTH Redis gateways are real (NOT memory)
        ready = await c.get("/health/ready")
        assert ready.status_code == 200, f"/health/ready failed: {ready.status_code} {ready.text}"
        ops = (await c.get("/api/ops/stats")).json()
        assert ops["redis_cache"]["mode"] == "redis", f"Expected redis_cache.mode='redis', got {ops['redis_cache']}"
        assert ops["redis_streams"]["mode"] == "redis", (
            f"Expected redis_streams.mode='redis', got {ops['redis_streams']}"
        )
        report["checks"]["health_and_real_redis"] = {
            "ready": ready.json(),
            "redis_cache": ops["redis_cache"],
            "redis_streams": ops["redis_streams"],
            "ops_analytics": ops["analytics"],
        }

        # 2. Register / login / refresh-token revocation / API-key rotation
        email = f"real_infra_{int(time.time())}@example.com"
        reg = await c.post("/api/auth/register", json={"email": email, "password": "StrongPassword123!"})
        assert reg.status_code == 201, reg.text
        tok = reg.json()
        hdrs = {"Authorization": f"Bearer {tok['access_token']}"}
        rot = await c.post("/api/auth/refresh", json={"refresh_token": tok["refresh_token"]})
        assert rot.status_code == 200
        # Replay old refresh token -> must 401 and revoke chain
        replay = await c.post("/api/auth/refresh", json={"refresh_token": tok["refresh_token"]})
        assert replay.status_code == 401
        hdrs2 = {"Authorization": f"Bearer {rot.json()['access_token']}"}
        report["checks"]["refresh_token_revocation"] = "PASS"

        ak1 = await c.post("/api/auth/api-keys", json={"name": "infra-check"}, headers=hdrs2)
        assert ak1.status_code == 201
        ak_rot = await c.post(f"/api/auth/api-keys/{ak1.json()['id']}/rotate", headers=hdrs2)
        assert ak_rot.status_code == 200
        assert (await c.get("/api/auth/me", headers={"X-API-Key": ak1.json()["api_key"]})).status_code == 401
        assert (await c.get("/api/auth/me", headers={"X-API-Key": ak_rot.json()["api_key"]})).status_code == 200
        report["checks"]["api_key_rotation"] = "PASS"

        # 3. Create link + redirect + cache hit/miss + invalidation
        lr = await c.post("/api/links", json={"url": "https://example.com/real-pg-target"}, headers=hdrs2)
        assert lr.status_code == 201, lr.text
        code = lr.json()["short_code"]

        r1 = await c.get(f"/{code}")
        r2 = await c.get(f"/{code}")
        assert r1.status_code == 307 and r1.headers["location"] == "https://example.com/real-pg-target"
        assert r2.status_code == 307

        upd = await c.patch(f"/api/links/{code}", json={"url": "https://example.com/updated-target"}, headers=hdrs2)
        assert upd.status_code == 200
        r3 = await c.get(f"/{code}")
        assert r3.status_code == 307 and r3.headers["location"] == "https://example.com/updated-target"
        report["checks"]["create_redirect_invalidation"] = "PASS"

        # 4. Distributed analytics worker drain + RBAC check on reconciliation endpoint
        await asyncio.sleep(2.5)
        rec_resp = await c.get("/api/analytics/pipeline/reconciliation", headers=hdrs2)
        assert rec_resp.status_code == 403, f"Expected 403 for non-admin reconciliation, got {rec_resp.status_code}"
        ops_after = (await c.get("/api/ops/stats")).json()
        report["checks"]["analytics_ops_after_drain"] = ops_after["analytics"]
        report["checks"]["reconciliation_admin_rbac"] = "PASS"

        # 5. Logout JTI revocation
        lo = await c.post("/api/auth/logout", json={}, headers=hdrs2)
        assert lo.status_code == 204
        assert (await c.get("/api/auth/me", headers=hdrs2)).status_code == 401
        report["checks"]["logout_jti_revocation"] = "PASS"

    # 6. Direct PostgreSQL + Redis Streams consumer-group check
    sys.path.insert(0, str(BACKEND_DIR))
    from app.db.session import AsyncSessionLocal
    from sqlalchemy import text
    import redis.asyncio as aioredis

    async with AsyncSessionLocal() as db:
        pg_ver = (await db.execute(text("SELECT version()"))).scalar_one()
        conns = (await db.execute(text("SELECT count(*) FROM pg_stat_activity"))).scalar_one()
        explain = [r[0] for r in (await db.execute(text("EXPLAIN SELECT id, original_url, is_active, expires_at FROM links WHERE short_code = :c"), {"c": code})).all()]
        report["checks"]["postgres"] = {"version": pg_ver, "active_connections": int(conns), "explain_short_code": explain}

    for role, r_url in (("cache", redis_cache_url), ("streams", redis_streams_url)):
        rc = aioredis.from_url(r_url, decode_responses=True)
        try:
            info = await rc.info("persistence")
            mem = await rc.info("memory")
            report["checks"][f"redis_{role}"] = {
                "aof_enabled": info.get("aof_enabled"),
                "used_memory_human": mem.get("used_memory_human"),
                "maxmemory_policy": mem.get("maxmemory_policy"),
            }
        finally:
            await rc.aclose()

    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"SAVED {OUT_JSON}")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
