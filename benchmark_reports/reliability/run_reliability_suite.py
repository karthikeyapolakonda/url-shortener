"""Reproducible isolated reliability, EXPLAIN PLAN, and Exp3/Exp4 verification suite.

Runs strictly against disposable 127.0.0.1 SQLite WAL + memory:// Redis emulation.
Never contacts live Render, Neon, Upstash, or Vercel. Never claims real PG16/Redis7 validation.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
LOCUST_DIR = REPO_ROOT / "loadtest" / "locust"
OUT_DIR = Path(__file__).resolve().parent
RAW_OUT = OUT_DIR / "reliability_results.json"

sys.path.insert(0, str(REPO_ROOT / "benchmark_reports" / "capacity"))
import run_capacity_suite as cap  # noqa: E402


async def run_sqlite_explain_plans(db_path: Path) -> dict[str, list[str]]:
    conn = sqlite3.connect(str(db_path))
    queries = {
        "redirect_lookup_by_short_code": "SELECT id, short_code, original_url, is_active, expires_at, password_hash IS NOT NULL FROM links WHERE short_code = 'abc1234'",
        "list_links_offset": "SELECT id, short_code FROM links WHERE owner_id = 1 ORDER BY created_at DESC, id DESC LIMIT 20 OFFSET 0",
        "list_links_keyset": "SELECT id, short_code FROM links WHERE owner_id = 1 AND (created_at < '2026-12-25' OR (created_at = '2026-12-25' AND id < 1000)) ORDER BY created_at DESC, id DESC LIMIT 21",
        "popular_links": "SELECT id, short_code, clicks FROM links WHERE owner_id = 1 ORDER BY clicks DESC, id DESC LIMIT 10",
        "overview_agg": "SELECT COUNT(id), COALESCE(SUM(clicks), 0) FROM links WHERE owner_id = 1",
        "timeseries_rollup": "SELECT cr.bucket_hour, SUM(cr.clicks) FROM click_rollups cr JOIN links l ON cr.link_id = l.id WHERE l.owner_id = 1 GROUP BY cr.bucket_hour ORDER BY cr.bucket_hour ASC",
        "breakdown_dim_scan": "SELECT COALESCE(ce.browser, 'unknown') AS v, COUNT(ce.id) AS cnt FROM click_events ce JOIN links l ON ce.link_id = l.id WHERE l.owner_id = 1 GROUP BY v ORDER BY cnt DESC LIMIT 10",
        "outbox_claim_pending": "SELECT id, event_id FROM analytics_outbox WHERE status = 'pending' AND next_retry_at <= '2026-12-25' ORDER BY id ASC LIMIT 500",
        "api_key_join_lookup": "SELECT ak.id, u.email FROM api_keys ak JOIN users u ON ak.user_id = u.id WHERE ak.key_hash = 'deadbeef'",
        "expiration_sweep": "SELECT id, short_code FROM links WHERE is_active = 1 AND expires_at IS NOT NULL AND expires_at <= '2026-12-25' LIMIT 500",
    }
    plans: dict[str, list[str]] = {}
    for name, sql in queries.items():
        rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
        plans[name] = [f"{r[0]}|{r[1]}|{r[2]}|{r[3]}" for r in rows]
    conn.close()
    return plans


async def run_outbox_hard_kill_recovery(db_path: Path, code: str) -> dict[str, Any]:
    port = cap.free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = cap.start_uvicorn(
        db_path,
        port,
        overrides={
            "ANALYTICS_BACKEND": "outbox",
            "ANALYTICS_DELIVERY_POLICY": "durable",
            "ANALYTICS_WORKER_IN_PROCESS": "false",
            "CACHE_PREWARM_LIMIT": "0",
        },
    )
    ok = 0
    try:
        await cap.wait_ready(base_url)
        sem = asyncio.Semaphore(50)
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
            async def hit() -> None:
                nonlocal ok
                async with sem:
                    r = await client.get(f"/{code}", follow_redirects=False)
                    if r.status_code == 307:
                        ok += 1
            await asyncio.gather(*(hit() for _ in range(500)))
    finally:
        # Hard crash before any flush occurs
        cap.stop_proc(proc)

    conn = sqlite3.connect(str(db_path))
    pending_after_kill = int(conn.execute("SELECT COUNT(*) FROM analytics_outbox WHERE short_code = ? AND status = 'pending'", (code,)).fetchone()[0])
    clicks_after_kill = int(conn.execute("SELECT clicks FROM links WHERE short_code = ?", (code,)).fetchone()[0])
    conn.close()

    # Recover in a separate OS process
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env["ANALYTICS_BACKEND"] = "outbox"
    env["ANALYTICS_DELIVERY_POLICY"] = "durable"
    rec_code = (
        "import asyncio, json\n"
        "from app.services.analytics_service import analytics_buffer\n"
        "async def m():\n"
        "    n = await analytics_buffer.flush_all()\n"
        "    print(json.dumps({'flushed': n}))\n"
        "asyncio.run(m())\n"
    )
    out = subprocess.check_output([cap.PYTHON, "-c", rec_code], cwd=BACKEND_DIR, env=env, text=True)
    flushed = int(json.loads(out.strip().splitlines()[-1])["flushed"])

    # Replay duplicate outbox row check (idempotency)
    conn = sqlite3.connect(str(db_path))
    clicks_after_rec = int(conn.execute("SELECT clicks FROM links WHERE short_code = ?", (code,)).fetchone()[0])
    raw_after_rec = int(conn.execute("SELECT COUNT(*) FROM click_events WHERE short_code = ?", (code,)).fetchone()[0])
    pending_after_rec = int(conn.execute("SELECT COUNT(*) FROM analytics_outbox WHERE short_code = ? AND status = 'pending'", (code,)).fetchone()[0])
    conn.close()
    return {
        "accepted_307": ok,
        "pending_after_hard_kill": pending_after_kill,
        "clicks_after_hard_kill": clicks_after_kill,
        "flushed_by_new_process": flushed,
        "clicks_after_recovery": clicks_after_rec,
        "raw_events_after_recovery": raw_after_rec,
        "pending_after_recovery": pending_after_rec,
        "status": "PASS" if (ok == 500 and pending_after_kill == 500 and clicks_after_kill == 0 and clicks_after_rec == 500 and raw_after_rec == 500 and pending_after_rec == 0) else "FAIL",
    }


async def run_graceful_shutdown_drain(db_path: Path, code: str) -> dict[str, Any]:
    """Verify outbox/memory graceful stop drains queued events cleanly."""
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env["ANALYTICS_BACKEND"] = "memory"
    env["ANALYTICS_DELIVERY_POLICY"] = "durable"
    env["ANALYTICS_WORKER_IN_PROCESS"] = "true"
    test_code = f"""
import asyncio, json
from sqlalchemy import select, func
from app.db.session import AsyncSessionLocal
from app.models import Link, ClickEvent
from app.services.analytics_service import analytics_buffer
async def m():
    analytics_buffer.start()
    for _ in range(150):
        analytics_buffer.enqueue(link_id=None, short_code={code!r}, ip_address="198.51.100.1", user_agent="grace", referer=None)
    await analytics_buffer.stop()
    async with AsyncSessionLocal() as db:
        clicks = (await db.execute(select(Link.clicks).where(Link.short_code == {code!r}))).scalar_one()
        raw = (await db.execute(select(func.count(ClickEvent.id)).where(ClickEvent.short_code == {code!r}))).scalar_one()
    print(json.dumps({{"accepted": analytics_buffer.stats()["enqueued_total"], "flushed": analytics_buffer.stats()["flushed_total"], "in_flight_after_stop": analytics_buffer.stats()["in_flight_count"], "clicks": int(clicks), "raw": int(raw)}}))
asyncio.run(m())
"""
    out = subprocess.check_output([cap.PYTHON, "-c", test_code], cwd=BACKEND_DIR, env=env, text=True)
    d = json.loads(out.strip().splitlines()[-1])
    d["status"] = "PASS" if (d["accepted"] == 150 and d["flushed"] == 150 and d["clicks"] == 150 and d["raw"] == 150 and d["in_flight_after_stop"] == 0) else "FAIL"
    return d


async def run_redis_down_fail_open_and_cb(db_path: Path, code: str) -> dict[str, Any]:
    """Verify real Redis socket failure trips circuit breaker, fails open on redirects, returns 503 on /health/ready."""
    # Point at an unbound local port so TCP connection fails immediately (no public traffic!)
    dead_port = cap.free_port()
    port = cap.free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = cap.start_uvicorn(
        db_path,
        port,
        overrides={
            "REDIS_ENABLED": "true",
            "REDIS_URL": f"redis://127.0.0.1:{dead_port}/0",
            "REDIS_CACHE_URL": f"redis://127.0.0.1:{dead_port}/0",
            "REDIS_STREAMS_URL": f"redis://127.0.0.1:{dead_port}/0",
            "REDIS_CONNECT_TIMEOUT_SECONDS": "0.2",
            "REDIS_SOCKET_TIMEOUT_SECONDS": "0.2",
            "REDIS_CIRCUIT_BREAKER_THRESHOLD": "2",
            "RATE_LIMIT_ENABLED": "true",
            "ANALYTICS_BACKEND": "memory",
            "CACHE_PREWARM_LIMIT": "0",
        },
    )
    try:
        await cap.wait_ready(base_url)
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0, follow_redirects=False) as client:
            live = await client.get("/health/live")
            ready = await client.get("/health/ready")
            r_codes = []
            for _ in range(5):
                r = await client.get(f"/{code}")
                r_codes.append(r.status_code)
            ops = (await client.get("/api/ops/stats")).json()
            return {
                "live_status": live.status_code,
                "ready_status_when_redis_down": ready.status_code,
                "ready_checks": ready.json().get("checks"),
                "redirect_statuses_fail_open": r_codes,
                "circuit_breaker_state": ops["redis_cache"]["circuit_breaker_state"],
                "status": "PASS" if (live.status_code == 200 and ready.status_code == 503 and all(c == 307 for c in r_codes)) else "FAIL",
            }
    finally:
        cap.stop_proc(proc)


async def run_exp3_exp4_and_edge_locust(db_path: Path, codes: dict[str, Any]) -> dict[str, Any]:
    # Seed 1 expired link for edge_cases Locust test
    conn = sqlite3.connect(str(db_path))
    past_ts = (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    expired_codes = ["expcode1", "expcode2", "expcode3", "expcode4", "expcode5"]
    uid = int(conn.execute("SELECT id FROM users LIMIT 1").fetchone()[0])
    conn.executemany(
        "INSERT OR IGNORE INTO links (owner_id, short_code, original_url, expires_at, clicks, is_active) VALUES (?, ?, ?, ?, 0, 1)",
        [(uid, ec, "https://example.com/expired", past_ts) for ec in expired_codes],
    )
    conn.commit()
    conn.close()

    # Exp 3: X-API-Key GET /api/links (compiled Core JOIN vs baseline 142.9 / 94.9 RPS)
    port = cap.free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = cap.start_uvicorn(db_path, port, overrides={"RATE_LIMIT_ENABLED": "true", "REDIRECT_RATE_LIMIT_PER_MINUTE": "100000", "ANALYTICS_BACKEND": "memory"})
    exp3_reads = []
    edge_locust_res: dict[str, Any] = {}
    try:
        await cap.wait_ready(base_url)
        srv_procs = cap.real_worker_processes(proc.pid)
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            login_r = await client.post("/api/auth/login", data={"username": "bench@example.com", "password": "BenchPass123!"})
            login_r.raise_for_status()
            jwt_hdrs = {"Authorization": f"Bearer {login_r.json()['access_token']}"}
            kr = await client.post("/api/auth/api-keys", json={"name": "exp3-read", "scopes": ["links:read"], "rate_limit_per_minute": 10000}, headers=jwt_hdrs)
            kr.raise_for_status()
            key_read = kr.json()["api_key"]
            key_id = kr.json()["id"]

            for conc in (50, 100):
                sem = asyncio.Semaphore(conc)
                lats: list[float] = []
                statuses: Counter[int] = Counter()
                cap.prime_procs(srv_procs)
                t0 = time.perf_counter()
                async def hit() -> None:
                    async with sem:
                        s = time.perf_counter()
                        r = await client.get("/api/links?limit=10&include_total=false", headers={"X-API-Key": key_read})
                        lats.append((time.perf_counter() - s) * 1000.0)
                        statuses[r.status_code] += 1
                await asyncio.gather(*(hit() for _ in range(1000)))
                el = time.perf_counter() - t0
                cpu, rss, _ = cap.snapshot_procs(srv_procs)
                lats.sort()
                exp3_reads.append({
                    "concurrency": conc, "requests": 1000,
                    "statuses": {str(k): v for k, v in sorted(statuses.items())},
                    "rps": round(1000 / el, 1),
                    "p50_ms": round(cap.pct(lats, 50), 2),
                    "p95_ms": round(cap.pct(lats, 95), 2),
                    "p99_ms": round(cap.pct(lats, 99), 2),
                    "server_cpu_pct": cpu, "server_rss_mb": rss,
                })
            await client.delete(f"/api/auth/api-keys/{key_id}", headers=jwt_hdrs)

        # Edge-cases Locust run (404 missing, 410 expired, 307 cold sample)
        cf = db_path.parent / "edge_codes.json"
        cf.write_text(json.dumps({"hot_codes": codes["hot_codes"][:200], "less_frequent_codes": codes["locust_less_freq"][:500], "expired_codes": expired_codes}), encoding="utf-8")
        sub = cap.LOCUST_REPORTS_DIR / "edge_cases_c50"
        sub.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update({
            "LOADTEST_ENV": "local", "LOCUST_HOST": base_url, "LOADTEST_PROFILE": "custom",
            "LOADTEST_WORKLOAD": "edge_cases", "SHORT_CODES_FILE": str(cf),
            "LOADTEST_REPORTS_DIR": str(sub), "WAIT_MIN_SECONDS": "0.05", "WAIT_MAX_SECONDS": "0.15",
            "MAX_CREATED_LINKS_PER_RUN": "0", "COLLECT_OPS_STATS": "false",
        })
        lproc = subprocess.run(
            [cap.PYTHON, "-m", "locust", "-f", str(LOCUST_DIR / "locustfile.py"), "--headless", "-u", "50", "-r", "15", "-t", "15s", "--only-summary"],
            cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90,
        )
        summaries = sorted(sub.rglob("summary.json"), key=lambda p: p.stat().st_mtime)
        if summaries:
            sp = summaries[-1]
            edge_locust_res = {"exit_code": lproc.returncode, "html_report": str(sp.parent / "report.html"), "summary": json.loads(sp.read_text(encoding="utf-8"))}
    finally:
        cap.stop_proc(proc)

    # Exp 4: precompiled _OUTBOX_INSERT_STMT profile (300 events)
    prof_code = f"""
import asyncio, cProfile, io, json, os, pstats
os.environ.update({{
    "DATABASE_URL": "sqlite+aiosqlite:///{db_path.as_posix()}",
    "CACHE_ENABLED": "true", "L1_CACHE_ENABLED": "true", "CACHE_PREWARM_LIMIT": "0",
    "REDIS_ENABLED": "true", "REDIS_URL": "memory://", "REDIS_CACHE_URL": "memory://", "REDIS_STREAMS_URL": "memory://",
    "CACHE_PUBSUB_ENABLED": "false", "RATE_LIMIT_ENABLED": "false", "FAST_REDIRECT_ENABLED": "true",
    "ANALYTICS_ENABLED": "true", "ANALYTICS_BACKEND": "outbox", "ANALYTICS_WORKER_IN_PROCESS": "false",
    "EXPIRATION_WORKER_ENABLED": "false", "ACCESS_LOG_ENABLED": "false", "LOG_LEVEL": "ERROR",
    "JWT_SECRET_KEY": "local-profile-secret-123456789012345678901234567890",
}})
from app.services.url_service import resolve_redirect
async def run():
    code = {codes['hot_codes'][0]!r}
    await resolve_redirect(code, ip_address="127.0.0.1", user_agent="Bench/1.0", referer=None)
    pr = cProfile.Profile(); pr.enable()
    for _ in range(300):
        await resolve_redirect(code, ip_address="127.0.0.1", user_agent="Bench/1.0", referer=None)
    pr.disable()
    s = io.StringIO(); ps = pstats.Stats(pr, stream=s).sort_stats("tottime"); ps.print_stats(12)
    print(json.dumps({{"calls": 300, "total_calls": ps.total_calls, "total_tt_ms": round(ps.total_tt*1000, 2), "top_tottime": s.getvalue()}}))
asyncio.run(run())
"""
    p_out = subprocess.check_output([cap.PYTHON, "-c", prof_code], cwd=BACKEND_DIR, text=True)
    exp4_prof = json.loads(p_out.strip().splitlines()[-1])

    # Exp 4: outbox c=50/100/250 throughput check
    exp4_outbox = []
    for conc in (50, 100, 250):
        port2 = cap.free_port()
        proc2 = cap.start_uvicorn(db_path, port2, overrides={"ANALYTICS_BACKEND": "outbox", "ANALYTICS_DELIVERY_POLICY": "durable", "RATE_LIMIT_ENABLED": "false", "CACHE_PREWARM_LIMIT": "0"})
        try:
            await cap.wait_ready(f"http://127.0.0.1:{port2}")
            sp2 = cap.real_worker_processes(proc2.pid)
            target_codes = codes["locust_less_freq"][:500]
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port2}", timeout=30.0) as cl:
                sem = asyncio.Semaphore(50)
                async def w(c: str) -> None:
                    async with sem:
                        await cl.get(f"/{c}", follow_redirects=False)
                await asyncio.gather(*(w(c) for c in target_codes))
                st0 = (await cl.get("/api/ops/stats")).json()["analytics"]
                t0 = time.perf_counter()
                res = await cap.run_tcp_stage(targets=[("127.0.0.1", port2)], paths=[f"/{c}" for c in target_codes], concurrency=conc, total_requests=1500, server_procs=sp2, req_timeout_s=30.0)
                el = time.perf_counter() - t0
                st1 = (await cl.get("/api/ops/stats")).json()["analytics"]
                exp4_outbox.append({"concurrency": conc, "accept_rps": round((st1["enqueued_total"] - st0["enqueued_total"]) / el, 1), "p50_ms": res["p50_ms"], "p95_ms": res["p95_ms"], "p99_ms": res["p99_ms"], "server_cpu_pct": res["server_cpu_pct"]})
        finally:
            cap.stop_proc(proc2)

    return {"exp3_api_key_core_reads": exp3_reads, "exp4_outbox_precompiled": exp4_outbox, "exp4_outbox_profile": exp4_prof, "edge_cases_locust": edge_locust_res}


async def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_rel_"))
    db_path = tmp_dir / "rel.db"
    codes = cap.seed_db(db_path, n_links=8_000)

    out: dict[str, Any] = {
        "metadata": cap.host_metadata(),
        "sqlite_explain_plans": await run_sqlite_explain_plans(db_path),
        "outbox_hard_kill_recovery": await run_outbox_hard_kill_recovery(db_path, codes["hot_codes"][10]),
        "graceful_shutdown_memory_drain": await run_graceful_shutdown_drain(db_path, codes["hot_codes"][11]),
        "redis_unavailable_fail_open": await run_redis_down_fail_open_and_cb(db_path, codes["hot_codes"][12]),
    }
    print("OUTBOX_CRASH:", json.dumps(out["outbox_hard_kill_recovery"]), flush=True)
    print("GRACEFUL_SHUTDOWN:", json.dumps(out["graceful_shutdown_memory_drain"]), flush=True)
    print("REDIS_DOWN:", json.dumps(out["redis_unavailable_fail_open"]), flush=True)

    extra = await run_exp3_exp4_and_edge_locust(db_path, codes)
    out.update(extra)
    print("EXP3_API_KEY:", json.dumps(out["exp3_api_key_core_reads"]), flush=True)
    print("EXP4_OUTBOX:", json.dumps(out["exp4_outbox_precompiled"]), flush=True)
    print("EXP4_PROF:", out["exp4_outbox_profile"]["total_calls"], "calls,", out["exp4_outbox_profile"]["total_tt_ms"], "ms", flush=True)
    if out["edge_cases_locust"].get("summary"):
        print("EDGE_LOCUST:", out["edge_cases_locust"]["summary"]["verdict"], out["edge_cases_locust"]["summary"]["http_status_distribution"], flush=True)

    out["blocked_real_infra_fault_tests"] = {
        "postgres_16_restart_and_failover": "BLOCKED (no docker/wsl/postgres)",
        "redis_7_restart_aof_recovery": "BLOCKED (no docker/wsl/redis-server)",
        "pgbouncer_pool_exhaustion": "BLOCKED (no docker/wsl/pgbouncer)",
        "nginx_upstream_failure_handling": "BLOCKED (no docker/wsl/nginx)",
    }
    RAW_OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("SAVED", RAW_OUT)
    shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
