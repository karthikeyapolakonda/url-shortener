"""Real Docker Compose fault-injection suite for Phase 11/12 (PG16 + dual Redis 7 + workers).

Executes ONLY against an isolated local Docker Compose stack (never production).
Refuses SQLite or memory:// Redis. Tests:
  1. Redis cache outage (`docker compose stop redis-cache`) -> `/health/ready` 503, redirects fail open 307
  2. Redis Streams outage + outbox fallback recovery (`docker compose stop redis-streams`)
     -> redirects return 307, worker drains `analytics_outbox` rows while/after Redis recovers
  3. Analytics worker hard kill (`docker compose kill analytics-worker-1`) -> worker-2 drains clicks
  4. Duplicate event_id idempotency on Redis Stream (`XADD` replay -> zero double-count)
  5. PostgreSQL outage & recovery (`docker compose stop postgres`) -> `/health/live` 200, `/health/ready` 503 -> 200
  6. Graceful API shutdown (`SIGTERM`) & restart -> `/health/ready` 200
  7. PgBouncer pool inspection under bounded concurrent queries (`SHOW POOLS;`)
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_OUT = Path(__file__).resolve().parent / "raw" / "fault_injection_real_infra.json"


def _dc(
    *args: str,
    timeout: int = 90,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "compose", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=timeout, check=check, env=env)


async def _wait_ready(client: httpx.AsyncClient, expected: int, timeout_s: float = 45.0) -> int:
    deadline = time.monotonic() + timeout_s
    last = 0
    while time.monotonic() < deadline:
        try:
            r = await client.get("/health/ready")
            last = r.status_code
            if last == expected:
                return last
        except Exception:
            last = 0
        await asyncio.sleep(0.5)
    return last


async def main() -> None:
    api_url = os.environ.get("TARGET_API_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("TEST_USER_BEARER_TOKEN", "")
    if "127.0.0.1" not in api_url and "localhost" not in api_url:
        raise SystemExit("BLOCKED: fault_injection_real_infra.py targets localhost Docker Compose ONLY.")
    if not token:
        raise SystemExit("BLOCKED: TEST_USER_BEARER_TOKEN required (from data/bench_env.sh).")

    hdrs = {"Authorization": f"Bearer {token}"}
    results: dict[str, Any] = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "target_api_url": api_url,
        "tests": {},
    }

    async with httpx.AsyncClient(base_url=api_url, timeout=10.0, follow_redirects=False) as c:
        ops0 = (await c.get("/api/ops/stats")).json()
        assert ops0["redis_cache"]["mode"] == "redis" and ops0["redis_streams"]["mode"] == "redis", (
            "BLOCKED: API is not connected to real dual Redis 7!"
        )
        # Create a dedicated test link
        lr = await c.post("/api/links", json={"url": "https://example.com/p11-fault-target"}, headers=hdrs)
        lr.raise_for_status()
        code = lr.json()["short_code"]
        assert (await c.get(f"/{code}")).status_code == 307
        await asyncio.sleep(1.5)

        # 1. Redis Cache outage -> ready=503, redirects stay 307 (fail-open), recover cleanly
        _dc("stop", "redis-cache")
        try:
            st_down = await _wait_ready(c, 503, 25.0)
            reds = [(await c.get(f"/{code}")).status_code for _ in range(10)]
        finally:
            _dc("start", "redis-cache")
        st_up = await _wait_ready(c, 200, 45.0)
        results["tests"]["redis_cache_outage"] = {
            "ready_when_down": st_down,
            "redirect_statuses_fail_open": reds,
            "ready_after_restore": st_up,
            "status": "PASS" if (st_down == 503 and all(x == 307 for x in reds) and st_up == 200) else "FAIL",
        }

        # 2. Redis Streams outage -> durable outbox fallback accepts redirects & drains via worker
        clicks_pre_streams = (await c.get(f"/api/links/{code}", headers=hdrs)).json()["clicks"]
        _dc("stop", "redis-streams")
        try:
            st_s_down = await _wait_ready(c, 503, 25.0)
            reds_s = [(await c.get(f"/{code}")).status_code for _ in range(20)]
            await asyncio.sleep(7.0)
            outbox_pending_during = _dc(
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                "postgres",
                "-d",
                "url_shortener",
                "-tAc",
                f"SELECT count(*) FROM analytics_outbox WHERE short_code = '{code}' AND status = 'pending';",
                check=False,
            ).stdout.strip()
        finally:
            _dc("start", "redis-streams")
        st_s_up = await _wait_ready(c, 200, 45.0)
        await asyncio.sleep(7.0)
        clicks_post_streams = (await c.get(f"/api/links/{code}", headers=hdrs)).json()["clicks"]
        outbox_pending_after = _dc(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "postgres",
            "-d",
            "url_shortener",
            "-tAc",
            f"SELECT count(*) FROM analytics_outbox WHERE short_code = '{code}' AND status = 'pending';",
            check=False,
        ).stdout.strip()
        delta_streams = clicks_post_streams - clicks_pre_streams
        results["tests"]["redis_streams_outage_and_outbox_recovery"] = {
            "ready_when_down": st_s_down,
            "redirect_statuses_during_outage": reds_s,
            "outbox_pending_during_outage": outbox_pending_during,
            "outbox_pending_after_recovery": outbox_pending_after,
            "clicks_delta": delta_streams,
            "ready_after_restore": st_s_up,
            "status": (
                "PASS"
                if (
                    st_s_down == 503
                    and all(x == 307 for x in reds_s)
                    and st_s_up == 200
                    and delta_streams >= 20
                    and outbox_pending_after == "0"
                )
                else "FAIL"
            ),
        }

        # 3. Analytics worker hard kill -> worker-2 stays running & drains clicks
        before_stats = (await c.get(f"/api/links/{code}", headers=hdrs)).json()["clicks"]
        _dc("kill", "analytics-worker-1")
        try:
            burst = [(await c.get(f"/{code}")).status_code for _ in range(100)]
            await asyncio.sleep(8.0)
            after_w2 = (await c.get(f"/api/links/{code}", headers=hdrs)).json()["clicks"]
        finally:
            _dc("start", "analytics-worker-1")
        results["tests"]["analytics_worker_hard_kill"] = {
            "burst_307s": sum(1 for x in burst if x == 307),
            "clicks_before": before_stats,
            "clicks_after_worker2_drain": after_w2,
            "delta": after_w2 - before_stats,
            "status": "PASS" if (all(x == 307 for x in burst) and (after_w2 - before_stats) >= 100) else "FAIL",
        }

        # 4. Duplicate event_id idempotency via Redis Stream XADD replay
        dup_event_id = f"p12-dup-{uuid4().hex}"
        now_iso = datetime.now(UTC).isoformat()
        payload = json.dumps(
            {
                "event_id": dup_event_id,
                "link_id": None,
                "short_code": code,
                "occurred_at": now_iso,
                "ip_hash": None,
                "user_agent": "p12-dup-check",
                "referer": None,
                "referrer_domain": None,
                "browser": "other",
                "os": "other",
                "device_type": "bot",
                "country": None,
            },
            separators=(",", ":"),
        )
        clicks_pre_dup = (await c.get(f"/api/links/{code}", headers=hdrs)).json()["clicks"]
        for _ in range(3):
            _dc(
                "exec",
                "-T",
                "redis-streams",
                "redis-cli",
                "XADD",
                "stream:v1:clicks",
                "*",
                "event_id",
                dup_event_id,
                "short_code",
                code,
                "payload",
                payload,
            )
        await asyncio.sleep(5.0)
        clicks_post_dup = (await c.get(f"/api/links/{code}", headers=hdrs)).json()["clicks"]
        dup_raw_cnt = _dc(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "postgres",
            "-d",
            "url_shortener",
            "-tAc",
            f"SELECT count(*) FROM click_events WHERE event_id = '{dup_event_id}';",
            check=False,
        ).stdout.strip()
        dup_delta = clicks_post_dup - clicks_pre_dup
        results["tests"]["analytics_duplicate_event_idempotency"] = {
            "replayed_copies": 3,
            "click_events_rows_inserted": dup_raw_cnt,
            "clicks_delta": dup_delta,
            "status": "PASS" if (dup_raw_cnt == "1" and dup_delta == 1) else "FAIL",
        }

        # 5. PostgreSQL outage & recovery
        _dc("stop", "postgres")
        try:
            st_pg_down = await _wait_ready(c, 503, 25.0)
            live_pg_down = (await c.get("/health/live")).status_code
        finally:
            _dc("start", "postgres")
            _dc("restart", "pgbouncer")
        st_pg_up = await _wait_ready(c, 200, 60.0)
        results["tests"]["postgres_outage"] = {
            "live_when_pg_down": live_pg_down,
            "ready_when_pg_down": st_pg_down,
            "ready_after_restore": st_pg_up,
            "status": "PASS" if (live_pg_down == 200 and st_pg_down == 503 and st_pg_up == 200) else "FAIL",
        }

        # 6. Graceful API shutdown (SIGTERM) & restart recovery
        _dc("kill", "-s", "SIGTERM", "api", check=False)
        await asyncio.sleep(2.0)
        _dc("start", "api")
        st_api_up = await _wait_ready(c, 200, 60.0)
        results["tests"]["graceful_api_shutdown"] = {
            "ready_after_restart": st_api_up,
            "status": "PASS" if st_api_up == 200 else "FAIL",
        }

        # 7. PgBouncer pool observation under bounded concurrent read bursts
        async def _hit_api() -> int:
            return (await c.get("/api/links", headers=hdrs)).status_code

        statuses = await asyncio.gather(*(_hit_api() for _ in range(30)))
        pg_pw = os.environ.get("PGPASSWORD") or os.environ.get("POSTGRES_PASSWORD", "")
        pgb_exec = ["exec", "-T"]
        pgb_env: dict[str, str] | None = None
        if pg_pw:
            # Pass variable name only so secret value never appears in subprocess argv
            pgb_exec.extend(["-e", "PGPASSWORD"])
            pgb_env = {**os.environ, "PGPASSWORD": pg_pw}
        pgb_exec.extend(
            [
                "pgbouncer",
                "psql",
                "-h",
                "127.0.0.1",
                "-p",
                "5432",
                "-U",
                "postgres",
                "pgbouncer",
                "-c",
                "SHOW POOLS;",
            ]
        )
        pools_out = _dc(*pgb_exec, check=False, env=pgb_env).stdout.strip()
        results["tests"]["pgbouncer_pool_inspection"] = {
            "concurrent_200s": sum(1 for s in statuses if s == 200),
            "total_requests": len(statuses),
            "show_pools": pools_out or "UNAVAILABLE",
            "status": "PASS" if all(s == 200 for s in statuses) else "WARNING",
        }

        # Cleanup test-owned link
        await c.delete(f"/api/links/{code}", headers=hdrs)

    RAW_OUT.parent.mkdir(parents=True, exist_ok=True)
    RAW_OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
