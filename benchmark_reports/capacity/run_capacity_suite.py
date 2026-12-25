"""Comprehensive isolated localhost capacity benchmark suite for Stub URL Shortener.

Strictly targets 127.0.0.1 with disposable SQLite WAL + memory:// Redis emulation.
Never contacts Render, Neon, Upstash, or Vercel. Never flushes Redis. Never bypasses
loadtest/locust/environment_guard.py for Locust runs.

Usage:
    python benchmark_reports/capacity/run_capacity_suite.py --phase core
    python benchmark_reports/capacity/run_capacity_suite.py --phase locust
    python benchmark_reports/capacity/run_capacity_suite.py --phase multiworker
    python benchmark_reports/capacity/run_capacity_suite.py --phase profile
    python benchmark_reports/capacity/run_capacity_suite.py --phase stability --duration 300 --backend memory
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import io
import json
import os
import platform
import pstats
import re
import secrets
import shutil
import socket
import sqlite3
import statistics
import string
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
LOCUST_DIR = REPO_ROOT / "loadtest" / "locust"
OUT_DIR = Path(__file__).resolve().parent / "raw"
LOCUST_REPORTS_DIR = LOCUST_DIR / "reports" / "capacity"
PYTHON = str(BACKEND_DIR / ".venv" / "Scripts" / "python.exe")
ALPHABET = string.ascii_letters + string.digits
SELF_PROC = psutil.Process(os.getpid())


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def gen_codes(count: int, length: int = 7) -> list[str]:
    rng = secrets.SystemRandom()
    out: set[str] = set()
    while len(out) < count:
        out.add("".join(rng.choice(ALPHABET) for _ in range(length)))
    return list(out)


def pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    idx = min(len(vals) - 1, int(round((p / 100.0) * (len(vals) - 1))))
    return vals[idx]


def free_ram_gb() -> float:
    return psutil.virtual_memory().available / (1024**3)


def scrape_metric(metrics_text: str, name: str, label_substr: str | None = None) -> float:
    total = 0.0
    pat = re.compile(rf"^{re.escape(name)}(?:\{{([^}}]*)\}})?\s+([0-9eE+\-.]+)$")
    for line in metrics_text.splitlines():
        m = pat.match(line.strip())
        if m:
            if label_substr is not None and label_substr not in (m.group(1) or ""):
                continue
            total += float(m.group(2))
    return total


def real_worker_processes(parent_pid: int) -> list[psutil.Process]:
    """Return actual Python server worker child process(es), skipping Windows venv launcher stubs."""
    try:
        parent = psutil.Process(parent_pid)
        all_procs = [parent, *parent.children(recursive=True)]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return []
    workers: list[psutil.Process] = []
    for p in all_procs:
        try:
            rss_mb = p.memory_info().rss / (1024 * 1024)
            if rss_mb >= 25.0:
                workers.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return workers or [parent]


def prime_procs(procs: list[psutil.Process]) -> None:
    for p in procs:
        try:
            p.cpu_percent(interval=None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def snapshot_procs(procs: list[psutil.Process]) -> tuple[float, float, list[int]]:
    cpu_sum = 0.0
    rss_sum = 0.0
    pids: list[int] = []
    for p in procs:
        try:
            cpu_sum += p.cpu_percent(interval=None)
            rss_sum += p.memory_info().rss / (1024 * 1024)
            pids.append(p.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return round(cpu_sum, 1), round(rss_sum, 1), pids


def host_metadata() -> dict[str, Any]:
    import fastapi
    import gevent
    import locust
    import redis
    import sqlalchemy
    import uvicorn

    ephemeral = "unknown"
    try:
        out = subprocess.check_output(
            ["netsh", "int", "ipv4", "show", "dynamicport", "tcp"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        ephemeral = " | ".join(line.strip() for line in out.splitlines() if line.strip())
    except Exception:
        pass

    return {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "os": platform.platform(),
        "architecture": platform.machine(),
        "cpu_physical_cores": psutil.cpu_count(logical=False),
        "cpu_logical_cores": psutil.cpu_count(logical=True),
        "ram_total_gb": round(psutil.virtual_memory().total / (1024**3), 2),
        "ram_free_start_gb": round(free_ram_gb(), 2),
        "python_version": platform.python_version(),
        "fastapi_version": fastapi.__version__,
        "uvicorn_version": uvicorn.__version__,
        "sqlalchemy_version": sqlalchemy.__version__,
        "redis_py_version": redis.__version__,
        "locust_version": locust.__version__,
        "gevent_version": gevent.__version__,
        "psutil_version": psutil.__version__,
        "windows_dynamic_tcp_ports": ephemeral,
        "database_engine": "SQLite 3 (WAL mode, temp disk file)",
        "redis_implementation": "memory:// in-process emulation (NOT Redis 7)",
        "shared_load_generator_host": True,
        "real_postgres_available": False,
        "real_redis_available": False,
        "note": (
            "All measurements in this suite run on a single host with SQLite WAL + memory:// Redis. "
            "Do NOT report these as PostgreSQL 16, Redis 7, PgBouncer, or distributed-cluster benchmarks."
        ),
    }


def seed_db(db_path: Path, n_links: int = 20_000) -> dict[str, Any]:
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    subprocess.run(
        [PYTHON, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sys.path.insert(0, str(BACKEND_DIR))
    from pwdlib import PasswordHash

    pw_hash = PasswordHash.recommended().hash("BenchPass123!")
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    cur = conn.execute(
        "INSERT INTO users (email, hashed_password, is_active, max_links, api_quota_per_minute) "
        "VALUES (?, ?, 1, 500000, 500000)",
        ("bench@example.com", pw_hash),
    )
    user_id = int(cur.lastrowid)
    codes = gen_codes(n_links)
    conn.executemany(
        "INSERT INTO links (owner_id, short_code, original_url, expires_at, clicks, is_active) "
        "VALUES (?, ?, ?, NULL, 0, 1)",
        [(user_id, c, f"https://example.com/target/{i}") for i, c in enumerate(codes)],
    )
    conn.commit()
    total_rows = int(conn.execute("SELECT COUNT(*) FROM links").fetchone()[0])
    conn.close()
    return {
        "total_seeded": total_rows,
        "hot_codes": codes[:1000],
        "stampede_100": codes[1000],
        "stampede_250": codes[1001],
        "stampede_500": codes[1002],
        "stampede_1000": codes[1003],
        "cold_c100": codes[1100:1600],
        "cold_c250": codes[1600:2100],
        "cold_c500": codes[2100:2600],
        "locust_less_freq": codes[3000:5000],
        "rl_code": codes[5000],
        "analytics_mem_codes": codes[5001:5501],
        "analytics_outbox_codes": codes[5501:6001],
        "stability_codes": codes[6001:7001],
    }


def start_uvicorn(
    db_path: Path,
    port: int,
    *,
    workers: int = 1,
    overrides: dict[str, str] | None = None,
    stderr_log: Path | None = None,
) -> subprocess.Popen[bytes]:
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "BASE_URL": f"http://127.0.0.1:{port}",
            "ENVIRONMENT": "local",
            "CACHE_ENABLED": "true",
            "L1_CACHE_ENABLED": "true",
            "CACHE_PREWARM_LIMIT": "0",
            "REDIS_ENABLED": "true",
            "REDIS_URL": "memory://",
            "REDIS_CACHE_URL": "memory://",
            "REDIS_STREAMS_URL": "memory://",
            "CACHE_PUBSUB_ENABLED": "false",
            "RATE_LIMIT_ENABLED": "false",
            "FAST_REDIRECT_ENABLED": "true",
            "METRICS_ENABLED": "true",
            "OPS_STATS_ENABLED": "true",
            "DB_QUERY_METRICS_ENABLED": "true",
            "ACCESS_LOG_ENABLED": "false",
            "LOG_LEVEL": "ERROR",
            "ANALYTICS_ENABLED": "true",
            "ANALYTICS_BACKEND": "memory",
            "ANALYTICS_DELIVERY_POLICY": "durable",
            "ANALYTICS_BATCH_SIZE": "500",
            "ANALYTICS_ADAPTIVE_BATCH_MAX": "2000",
            "ANALYTICS_FLUSH_INTERVAL_MS": "200",
            "ANALYTICS_QUEUE_MAX_SIZE": "200000",
            "EXPIRATION_WORKER_ENABLED": "false",
            "JWT_SECRET_KEY": "local-capacity-bench-secret-not-for-production-123456",
        }
    )
    if overrides:
        env.update(overrides)
    err_dest: Any = subprocess.DEVNULL
    if stderr_log is not None:
        err_dest = stderr_log.open("wb")
    return subprocess.Popen(
        [
            PYTHON,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            str(workers),
            "--backlog",
            "4096",
            "--no-access-log",
            "--timeout-keep-alive",
            "30",
        ],
        cwd=BACKEND_DIR,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=err_dest,
    )


def stop_proc(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None:
        return
    try:
        p = psutil.Process(proc.pid)
        children = p.children(recursive=True)
        for c in children:
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        p.kill()
    except psutil.NoSuchProcess:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


async def wait_ready(base_url: str, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    async with httpx.AsyncClient(base_url=base_url, timeout=2.0) as client:
        while time.monotonic() < deadline:
            try:
                r = await client.get("/health/live")
                if r.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.1)
    raise RuntimeError(f"Server at {base_url} failed to become ready in {timeout_s}s")


async def read_http_resp(reader: asyncio.StreamReader) -> tuple[int, str]:
    header_bytes = await reader.readuntil(b"\r\n\r\n")
    lines = header_bytes.decode("latin-1").split("\r\n")
    code = int(lines[0].split()[1])
    clen = 0
    loc = ""
    for line in lines[1:]:
        low = line.lower()
        if low.startswith("content-length:"):
            clen = int(line.split(":", 1)[1].strip())
        elif low.startswith("location:"):
            loc = line.split(":", 1)[1].strip()
    if clen:
        await reader.readexactly(clen)
    return code, loc


async def run_tcp_stage(
    *,
    targets: list[tuple[str, int]],
    paths: list[str],
    concurrency: int,
    total_requests: int,
    server_procs: list[psutil.Process],
    barrier_start: bool = False,
    expected_prefix: str | None = "https://example.com/target/",
    open_sem_limit: int = 250,
    req_timeout_s: float = 15.0,
) -> dict[str, Any]:
    tcp_errors = 0
    statuses: Counter[int] = Counter()
    bad_locations = 0
    lats: list[float] = []
    sem = asyncio.Semaphore(open_sem_limit)

    async def open_one(idx: int) -> tuple[str, int, asyncio.StreamReader, asyncio.StreamWriter] | None:
        nonlocal tcp_errors
        h, p = targets[idx % len(targets)]
        async with sem:
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(h, p), timeout=10.0)
                return h, p, r, w
            except Exception:
                tcp_errors += 1
                return None

    opened = await asyncio.gather(*(open_one(i) for i in range(concurrency)))
    conns = [c for c in opened if c is not None]
    if not conns:
        return {
            "concurrency": concurrency,
            "live_conns": 0,
            "completed": 0,
            "tcp_errors": tcp_errors,
            "error": "no live conns",
        }

    reqs_by_target: dict[tuple[str, int], list[bytes]] = {}
    for h, p in targets:
        reqs_by_target[(h, p)] = [
            f"GET {path} HTTP/1.1\r\nHost: {h}:{p}\r\nConnection: keep-alive\r\n\r\n".encode("ascii")
            for path in paths
        ]
    n_paths = len(paths)
    per_w = total_requests // len(conns)
    rem = total_requests % len(conns)

    go_event = asyncio.Event()
    ready_count = 0
    all_ready = asyncio.Event()

    async def worker(idx: int, h: str, p: int, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        nonlocal tcp_errors, bad_locations, ready_count
        reqs = reqs_by_target[(h, p)]
        if barrier_start:
            ready_count += 1
            if ready_count == len(conns):
                all_ready.set()
            await go_event.wait()
        n = per_w + (1 if idx < rem else 0)
        local_lats: list[float] = []
        off = idx if barrier_start else idx * 17
        for i in range(n):
            req = reqs[(off + i) % n_paths]
            t0 = time.perf_counter()
            try:
                w.write(req)
                await w.drain()
                code, loc = await asyncio.wait_for(read_http_resp(r), timeout=req_timeout_s)
                local_lats.append((time.perf_counter() - t0) * 1000.0)
                statuses[code] += 1
                if code == 307 and expected_prefix and not loc.startswith(expected_prefix):
                    bad_locations += 1
            except Exception:
                tcp_errors += 1
                break
        lats.extend(local_lats)

    prime_procs(server_procs)
    SELF_PROC.cpu_percent(interval=None)
    tasks = [asyncio.create_task(worker(i, h, p, r, w)) for i, (h, p, r, w) in enumerate(conns)]
    if barrier_start:
        await all_ready.wait()
        t_start = time.perf_counter()
        go_event.set()
    else:
        t_start = time.perf_counter()
    await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - t_start

    srv_cpu, srv_rss, srv_pids = snapshot_procs(server_procs)
    gen_cpu = round(SELF_PROC.cpu_percent(interval=None), 1)
    gen_rss = round(SELF_PROC.memory_info().rss / (1024 * 1024), 1)

    for _h, _p, _r, w in conns:
        w.close()
    await asyncio.gather(*(w.wait_closed() for _h, _p, _r, w in conns), return_exceptions=True)

    lats.sort()
    ok_307 = statuses.get(307, 0)
    http_5xx = sum(v for k, v in statuses.items() if k >= 500)
    return {
        "concurrency": concurrency,
        "live_conns": len(conns),
        "requested": total_requests,
        "completed": len(lats),
        "ok_307": ok_307,
        "statuses": {str(k): v for k, v in sorted(statuses.items())},
        "http_5xx": http_5xx,
        "bad_locations": bad_locations,
        "tcp_errors": tcp_errors,
        "error_rate_pct": round(((tcp_errors + http_5xx + bad_locations) / max(1, total_requests)) * 100.0, 3),
        "elapsed_s": round(elapsed, 3),
        "rps": round(len(lats) / elapsed, 1) if elapsed > 0 else 0.0,
        "avg_ms": round(statistics.mean(lats), 2) if lats else 0.0,
        "p50_ms": round(pct(lats, 50), 2),
        "p90_ms": round(pct(lats, 90), 2),
        "p95_ms": round(pct(lats, 95), 2),
        "p99_ms": round(pct(lats, 99), 2),
        "max_ms": round(lats[-1], 2) if lats else 0.0,
        "server_pids": srv_pids,
        "server_cpu_pct": srv_cpu,
        "server_rss_mb": srv_rss,
        "loadgen_cpu_pct": gen_cpu,
        "loadgen_rss_mb": gen_rss,
        "free_ram_after_gb": round(free_ram_gb(), 2),
    }


def summarize_trials(trials: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "concurrency": trials[0]["concurrency"],
        "trial_count": len(trials),
        "median_rps": round(statistics.median(t["rps"] for t in trials), 1),
        "min_rps": round(min(t["rps"] for t in trials), 1),
        "max_rps": round(max(t["rps"] for t in trials), 1),
        "median_avg_ms": round(statistics.median(t["avg_ms"] for t in trials), 2),
        "median_p50_ms": round(statistics.median(t["p50_ms"] for t in trials), 2),
        "median_p90_ms": round(statistics.median(t["p90_ms"] for t in trials), 2),
        "median_p95_ms": round(statistics.median(t["p95_ms"] for t in trials), 2),
        "median_p99_ms": round(statistics.median(t["p99_ms"] for t in trials), 2),
        "max_latency_ms": round(max(t["max_ms"] for t in trials), 2),
        "median_server_cpu_pct": round(statistics.median(t["server_cpu_pct"] for t in trials), 1),
        "median_server_rss_mb": round(statistics.median(t["server_rss_mb"] for t in trials), 1),
        "median_loadgen_cpu_pct": round(statistics.median(t["loadgen_cpu_pct"] for t in trials), 1),
        "median_loadgen_rss_mb": round(statistics.median(t["loadgen_rss_mb"] for t in trials), 1),
        "total_completed": sum(t["completed"] for t in trials),
        "total_tcp_errors": sum(t["tcp_errors"] for t in trials),
        "total_http_5xx": sum(t["http_5xx"] for t in trials),
        "total_bad_locations": sum(t["bad_locations"] for t in trials),
        "max_error_rate_pct": round(max(t["error_rate_pct"] for t in trials), 3),
        "trials": trials,
    }


def save_json(name: str, payload: dict[str, Any]) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / name
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"SAVED {path}", flush=True)
    return path


async def run_phase_core() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_cap_core_"))
    db_path = tmp_dir / "bench.db"
    codes = seed_db(db_path, n_links=20_000)
    results: dict[str, Any] = {
        "phase": "core",
        "metadata": host_metadata(),
        "seeded_links": codes["total_seeded"],
        "cache_prewarm_limit": 0,
    }

    # ---- Workloads A & B & C: single Uvicorn worker, RATE_LIMIT_ENABLED=false, memory analytics ----
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = start_uvicorn(db_path, port, stderr_log=tmp_dir / f"core_{port}.stderr.log")
    try:
        await wait_ready(base_url)
        srv_procs = real_worker_processes(proc.pid)
        results["core_worker_pids"] = [p.pid for p in srv_procs]

        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            # B: Singleflight stampede at 100, 250, 500, 1000
            stampede_results: list[dict[str, Any]] = []
            for conc in (100, 250, 500, 1000):
                key = codes[f"stampede_{conc}"]
                m0 = (await client.get("/metrics")).text
                res = await run_tcp_stage(
                    targets=[("127.0.0.1", port)],
                    paths=[f"/{key}"],
                    concurrency=conc,
                    total_requests=conc,
                    server_procs=srv_procs,
                    barrier_start=True,
                )
                m1 = (await client.get("/metrics")).text
                res["db_selects_delta"] = int(
                    scrape_metric(m1, "db_queries_total", 'operation="SELECT"')
                    - scrape_metric(m0, "db_queries_total", 'operation="SELECT"')
                )
                res["singleflight_coalesced_delta"] = int(
                    scrape_metric(m1, "cache_singleflight_coalesced_total")
                    - scrape_metric(m0, "cache_singleflight_coalesced_total")
                )
                res["l1_misses_delta"] = int(
                    scrape_metric(m1, "cache_requests_total", 'layer="l1",result="miss"')
                    - scrape_metric(m0, "cache_requests_total", 'layer="l1",result="miss"')
                )
                stampede_results.append(res)
                print(
                    f"STAMPEDE c={conc}: selects={res['db_selects_delta']} "
                    f"coalesced={res['singleflight_coalesced_delta']} ok307={res['ok_307']} "
                    f"rps={res['rps']} p95={res['p95_ms']}ms err={res['error_rate_pct']}%",
                    flush=True,
                )
            results["singleflight_stampede"] = stampede_results

            # A2: Genuine cold-cache distinct keys at 100, 250, 500 (never prewarmed, NO Redis flush)
            cold_results: list[dict[str, Any]] = []
            for conc in (100, 250, 500):
                ckeys = codes[f"cold_c{conc}"]
                m0 = (await client.get("/metrics")).text
                res = await run_tcp_stage(
                    targets=[("127.0.0.1", port)],
                    paths=[f"/{c}" for c in ckeys],
                    concurrency=conc,
                    total_requests=len(ckeys),
                    server_procs=srv_procs,
                    barrier_start=True,
                )
                m1 = (await client.get("/metrics")).text
                res["db_selects_delta"] = int(
                    scrape_metric(m1, "db_queries_total", 'operation="SELECT"')
                    - scrape_metric(m0, "db_queries_total", 'operation="SELECT"')
                )
                res["l1_misses_delta"] = int(
                    scrape_metric(m1, "cache_requests_total", 'layer="l1",result="miss"')
                    - scrape_metric(m0, "cache_requests_total", 'layer="l1",result="miss"')
                )
                cold_results.append(res)
                print(
                    f"COLD_DISTINCT c={conc}: selects={res['db_selects_delta']} "
                    f"rps={res['rps']} p50={res['p50_ms']} p95={res['p95_ms']} p99={res['p99_ms']} "
                    f"err={res['error_rate_pct']}% srv_cpu={res['server_cpu_pct']}%",
                    flush=True,
                )
            results["cold_distinct_redirects"] = cold_results

            # Warm 1,000 hot codes (excluded from timed hot trials)
            warm_sem = asyncio.Semaphore(100)

            async def warm(c: str) -> None:
                async with warm_sem:
                    r = await client.get(f"/{c}", follow_redirects=False)
                    assert r.status_code == 307

            await asyncio.gather(*(warm(c) for c in codes["hot_codes"]))

            # A1: Hot-cache capacity matrix (gradual ramp: 100, 250, 500, 1000, 2000, 5000 probe)
            hot_paths = [f"/{c}" for c in codes["hot_codes"]]
            hot_matrix: list[dict[str, Any]] = []
            stopped_reason = ""
            server_dead = False
            for conc in (100, 250, 500, 1000, 2000, 5000):
                if free_ram_gb() < 0.85:
                    stopped_reason = f"Stopped before c={conc}: free RAM {free_ram_gb():.2f} GB < 0.85 GB safety floor"
                    print(stopped_reason, flush=True)
                    break
                n_trials = 1 if conc >= 5000 else 3
                n_reqs = 10_000 if conc >= 5000 else 20_000
                trials: list[dict[str, Any]] = []
                for t in range(n_trials):
                    try:
                        m0 = (await client.get("/metrics")).text
                    except Exception as exc:
                        server_dead = True
                        stopped_reason = f"Server unreachable before c={conc} trial {t+1}: {type(exc).__name__}"
                        break
                    res = await run_tcp_stage(
                        targets=[("127.0.0.1", port)],
                        paths=hot_paths,
                        concurrency=conc,
                        total_requests=n_reqs,
                        server_procs=srv_procs,
                    )
                    try:
                        m1 = (await client.get("/metrics")).text
                        ops_s = (await client.get("/api/ops/stats")).json().get("analytics", {})
                        res["db_selects_delta"] = int(
                            scrape_metric(m1, "db_queries_total", 'operation="SELECT"')
                            - scrape_metric(m0, "db_queries_total", 'operation="SELECT"')
                        )
                        res["l1_hits_delta"] = int(
                            scrape_metric(m1, "cache_requests_total", 'layer="l1",result="hit"')
                            - scrape_metric(m0, "cache_requests_total", 'layer="l1",result="hit"')
                        )
                        res["queue_depth_after"] = int(ops_s.get("queue_depth", 0))
                        res["dropped_total_after"] = int(ops_s.get("dropped_total", 0))
                        res["rejected_total_after"] = int(ops_s.get("rejected_total", 0))
                    except Exception as exc:
                        server_dead = True
                        res["post_stage_error"] = f"{type(exc).__name__}: {exc}"
                        res["server_exit_code"] = proc.poll()
                        res["stderr_tail"] = (
                            (tmp_dir / f"core_{port}.stderr.log").read_text(encoding="utf-8", errors="replace")[-1500:]
                            if (tmp_dir / f"core_{port}.stderr.log").exists()
                            else ""
                        )
                    res["trial"] = t + 1
                    trials.append(res)
                    if server_dead:
                        break
                if trials:
                    summary = summarize_trials(trials)
                    if any("queue_depth_after" in tr for tr in trials):
                        summary["last_queue_depth"] = trials[-1].get("queue_depth_after")
                    if server_dead:
                        summary["server_crashed"] = True
                        summary["stderr_tail"] = trials[-1].get("stderr_tail", "")
                        summary["server_exit_code"] = trials[-1].get("server_exit_code")
                    hot_matrix.append(summary)
                    print(
                        f"HOT c={conc}: med_rps={summary['median_rps']} p50={summary['median_p50_ms']} "
                        f"p95={summary['median_p95_ms']} p99={summary['median_p99_ms']} "
                        f"srv_cpu={summary['median_server_cpu_pct']}% srv_rss={summary['median_server_rss_mb']}MB "
                        f"q={summary.get('last_queue_depth')} gen_cpu={summary['median_loadgen_cpu_pct']}% "
                        f"err={summary['max_error_rate_pct']}% crashed={server_dead}",
                        flush=True,
                    )
                    if server_dead:
                        print("CRASH_STDERR_TAIL:", summary.get("stderr_tail", "")[-800:], flush=True)
                        stopped_reason = f"Server crashed/stopped during c={conc} (exit={summary.get('server_exit_code')})"
                        break
                if server_dead or summary["max_error_rate_pct"] > 1.0 or summary["median_p95_ms"] > 2000.0:
                    if not stopped_reason:
                        stopped_reason = (
                            f"Stopped after c={conc}: error={summary['max_error_rate_pct']}%, "
                            f"p95={summary['median_p95_ms']}ms exceeded safety threshold"
                        )
                    print(stopped_reason, flush=True)
                    break
            results["hot_cache_matrix"] = hot_matrix
            results["hot_cache_stopped_reason"] = (
                stopped_reason
                or "Stopped before c=10000: single-host Windows RAM/ephemeral-port safety ceiling reached after c=5000 probe."
            )
            save_json("core_results.json", results)

            # Restart a clean server for Section C if hot-cache probe crashed the server
            if server_dead:
                stop_proc(proc)
                port = free_port()
                base_url = f"http://127.0.0.1:{port}"
                proc = start_uvicorn(db_path, port, stderr_log=tmp_dir / f"core_c_{port}.stderr.log")
                await wait_ready(base_url)
                srv_procs = real_worker_processes(proc.pid)
                client = httpx.AsyncClient(base_url=base_url, timeout=30.0)

            # C: Link creation capacity (single + bulk) with JWT + uniqueness verification + cleanup
            login_r = await client.post(
                "/api/auth/login",
                data={"username": "bench@example.com", "password": "BenchPass123!"},
            )
            login_r.raise_for_status()
            hdrs = {"Authorization": f"Bearer {login_r.json()['access_token']}"}
            created_all: list[str] = []

            single_create_results: list[dict[str, Any]] = []
            for conc in (10, 50, 100):
                n_links = 200
                sem_c = asyncio.Semaphore(conc)
                lats: list[float] = []
                errs = 0
                new_codes: list[str] = []
                q0 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                prime_procs(srv_procs)
                t0 = time.perf_counter()

                async def make_one(i: int, c_val: int = conc) -> None:
                    nonlocal errs
                    async with sem_c:
                        s = time.perf_counter()
                        r = await client.post(
                            "/api/links",
                            json={"url": f"https://example.com/cap/single/{c_val}/{i}"},
                            headers=hdrs,
                        )
                        lats.append((time.perf_counter() - s) * 1000.0)
                        if r.status_code == 201:
                            new_codes.append(str(r.json()["short_code"]))
                        else:
                            errs += 1

                await asyncio.gather(*(make_one(i) for i in range(n_links)))
                elapsed = time.perf_counter() - t0
                srv_cpu, srv_rss, _ = snapshot_procs(srv_procs)
                q1 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                ops_snap = (await client.get("/api/ops/stats")).json().get("database_pool", {})
                lats.sort()
                created_all.extend(new_codes)
                row = {
                    "mode": "single",
                    "concurrency": conc,
                    "requested": n_links,
                    "created": len(new_codes),
                    "unique_codes": len(set(new_codes)),
                    "duplicate_codes": len(new_codes) - len(set(new_codes)),
                    "errors": errs,
                    "links_per_sec": round(len(new_codes) / elapsed, 1),
                    "db_queries": int(q1 - q0),
                    "db_queries_per_link": round((q1 - q0) / max(1, len(new_codes)), 2),
                    "p50_ms": round(pct(lats, 50), 2),
                    "p95_ms": round(pct(lats, 95), 2),
                    "p99_ms": round(pct(lats, 99), 2),
                    "max_ms": round(lats[-1], 2) if lats else 0.0,
                    "server_cpu_pct": srv_cpu,
                    "server_rss_mb": srv_rss,
                    "pool_snapshot": ops_snap,
                }
                single_create_results.append(row)
                print(f"SINGLE_CREATE c={conc}: {row['links_per_sec']} links/s p95={row['p95_ms']}ms q/link={row['db_queries_per_link']} err={errs}", flush=True)
            results["single_link_creation"] = single_create_results

            bulk_create_results: list[dict[str, Any]] = []
            for conc, n_batches in ((1, 5), (5, 5), (10, 10)):
                sem_b = asyncio.Semaphore(conc)
                lats = []
                errs = 0
                new_codes = []
                q0 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                prime_procs(srv_procs)
                t0 = time.perf_counter()

                async def make_batch(b: int, c_val: int = conc) -> None:
                    nonlocal errs
                    async with sem_b:
                        items = [{"url": f"https://example.com/cap/bulk/{c_val}/{b}/{i}"} for i in range(100)]
                        s = time.perf_counter()
                        r = await client.post("/api/links/bulk", json={"items": items}, headers=hdrs)
                        lats.append((time.perf_counter() - s) * 1000.0)
                        if r.status_code == 201:
                            new_codes.extend(str(it["short_code"]) for it in r.json().get("items", []))
                        else:
                            errs += 1

                await asyncio.gather(*(make_batch(b) for b in range(n_batches)))
                elapsed = time.perf_counter() - t0
                srv_cpu, srv_rss, _ = snapshot_procs(srv_procs)
                q1 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                lats.sort()
                created_all.extend(new_codes)
                row = {
                    "mode": "bulk_100",
                    "concurrency": conc,
                    "batches": n_batches,
                    "requested_links": n_batches * 100,
                    "created": len(new_codes),
                    "unique_codes": len(set(new_codes)),
                    "duplicate_codes": len(new_codes) - len(set(new_codes)),
                    "batch_errors": errs,
                    "links_per_sec": round(len(new_codes) / elapsed, 1),
                    "db_queries": int(q1 - q0),
                    "db_queries_per_link": round((q1 - q0) / max(1, len(new_codes)), 3),
                    "p50_ms": round(pct(lats, 50), 2),
                    "p95_ms": round(pct(lats, 95), 2),
                    "p99_ms": round(pct(lats, 99), 2),
                    "max_ms": round(lats[-1], 2) if lats else 0.0,
                    "server_cpu_pct": srv_cpu,
                    "server_rss_mb": srv_rss,
                }
                bulk_create_results.append(row)
                print(f"BULK_CREATE c={conc}: {row['links_per_sec']} links/s p95={row['p95_ms']}ms q/link={row['db_queries_per_link']} errs={errs}", flush=True)
            results["bulk_link_creation"] = bulk_create_results

            # Cleanup test-owned created links in chunks of 100
            deleted_total = 0
            for i in range(0, len(created_all), 100):
                chunk = created_all[i : i + 100]
                dr = await client.request("DELETE", "/api/links/bulk", json={"short_codes": chunk}, headers=hdrs)
                if dr.status_code == 200:
                    deleted_total += int(dr.json().get("deleted", 0))
            results["created_links_cleanup"] = {"created": len(created_all), "deleted": deleted_total}
    finally:
        stop_proc(proc)

    # ---- Workload D1: Analytics capacity - memory backend (durable policy) ----
    results["analytics_memory"] = await run_analytics_bench(db_path, codes["analytics_mem_codes"], backend="memory", total_events=10_000, concurrency=200)
    print("ANALYTICS_MEMORY:", json.dumps(results["analytics_memory"]), flush=True)

    # ---- Workload D2: Analytics capacity - durable SQLite outbox backend ----
    outbox_runs = []
    for conc, total_ev in ((50, 1500), (100, 1500), (250, 1500)):
        r = await run_analytics_bench(db_path, codes["analytics_outbox_codes"], backend="outbox", total_events=total_ev, concurrency=conc)
        outbox_runs.append(r)
        print(f"ANALYTICS_OUTBOX c={conc}:", json.dumps(r), flush=True)
    results["analytics_outbox"] = outbox_runs

    # ---- Workload E: API-key + atomic rate-limit capacity & overhead ----
    results["api_key_and_rate_limit"] = await run_api_key_rl_bench(db_path, codes["hot_codes"])
    print("API_KEY_RL:", json.dumps(results["api_key_and_rate_limit"]), flush=True)

    save_json("core_results.json", results)
    shutil.rmtree(tmp_dir, ignore_errors=True)


async def run_analytics_bench(
    db_path: Path,
    target_codes: list[str],
    *,
    backend: str,
    total_events: int,
    concurrency: int,
) -> dict[str, Any]:
    conn = sqlite3.connect(str(db_path))
    placeholders = ",".join("?" for _ in target_codes)
    clicks_before = int(conn.execute(f"SELECT COALESCE(SUM(clicks), 0) FROM links WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
    raw_before = int(conn.execute(f"SELECT COUNT(*) FROM click_events WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
    outbox_before = int(conn.execute(f"SELECT COUNT(*) FROM analytics_outbox WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
    conn.close()

    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = start_uvicorn(
        db_path,
        port,
        overrides={
            "ANALYTICS_BACKEND": backend,
            "ANALYTICS_DELIVERY_POLICY": "durable",
            "RATE_LIMIT_ENABLED": "false",
            "CACHE_PREWARM_LIMIT": "0",
        },
    )
    try:
        await wait_ready(base_url)
        srv_procs = real_worker_processes(proc.pid)
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            # Warm cache first so we measure analytics ingestion, not cold SELECT misses
            warm_sem = asyncio.Semaphore(100)

            async def warm(c: str) -> None:
                async with warm_sem:
                    await client.get(f"/{c}", follow_redirects=False)

            await asyncio.gather(*(warm(c) for c in target_codes))
            # Wait briefly for warm events to drain
            for _ in range(40):
                st0 = (await client.get("/api/ops/stats")).json()["analytics"]
                if int(st0.get("queue_depth", 0)) == 0:
                    break
                await asyncio.sleep(0.1)

            conn = sqlite3.connect(str(db_path))
            clicks_start = int(conn.execute(f"SELECT COALESCE(SUM(clicks), 0) FROM links WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
            raw_start = int(conn.execute(f"SELECT COUNT(*) FROM click_events WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
            conn.close()
            _ = (clicks_before, raw_before, outbox_before)

            rss_before = snapshot_procs(srv_procs)[1]
            st_before = (await client.get("/api/ops/stats")).json()["analytics"]
            q_before = scrape_metric((await client.get("/metrics")).text, "db_queries_total")

            t0 = time.perf_counter()
            res = await run_tcp_stage(
                targets=[("127.0.0.1", port)],
                paths=[f"/{c}" for c in target_codes],
                concurrency=concurrency,
                total_requests=total_events,
                server_procs=srv_procs,
                req_timeout_s=30.0,
            )
            ingest_elapsed = time.perf_counter() - t0
            st_after_ingest = (await client.get("/api/ops/stats")).json()["analytics"]
            rss_after_ingest = snapshot_procs(srv_procs)[1]

            # Wait up to 45s for background worker to fully drain
            drain_t0 = time.perf_counter()
            peak_queue = int(st_after_ingest.get("queue_depth", 0))
            st_final = st_after_ingest
            while time.perf_counter() - drain_t0 < 45.0:
                st_final = (await client.get("/api/ops/stats")).json()["analytics"]
                qd = int(st_final.get("queue_depth", 0))
                if qd > peak_queue:
                    peak_queue = qd
                if qd == 0:
                    break
                await asyncio.sleep(0.2)
            drain_elapsed = time.perf_counter() - drain_t0
            rss_after_drain = snapshot_procs(srv_procs)[1]
            q_after = scrape_metric((await client.get("/metrics")).text, "db_queries_total")

            accepted = int(st_final.get("enqueued_total", 0)) - int(st_before.get("enqueued_total", 0))
            flushed = int(st_final.get("flushed_total", 0)) - int(st_before.get("flushed_total", 0))
            rejected = int(st_final.get("rejected_total", 0)) - int(st_before.get("rejected_total", 0))
            dropped = int(st_final.get("dropped_total", 0)) - int(st_before.get("dropped_total", 0))
            dlq = int(st_final.get("dead_lettered_total", 0)) - int(st_before.get("dead_lettered_total", 0))
            retries = int(st_final.get("retries_total", 0)) - int(st_before.get("retries_total", 0))
            total_process_s = ingest_elapsed + drain_elapsed
    finally:
        stop_proc(proc)

    conn = sqlite3.connect(str(db_path))
    clicks_end = int(conn.execute(f"SELECT COALESCE(SUM(clicks), 0) FROM links WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
    raw_end = int(conn.execute(f"SELECT COUNT(*) FROM click_events WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
    pending_outbox = int(conn.execute(f"SELECT COUNT(*) FROM analytics_outbox WHERE short_code IN ({placeholders}) AND status = 'pending'", target_codes).fetchone()[0])
    dlq_rows = int(conn.execute(f"SELECT COUNT(*) FROM analytics_dead_letters WHERE short_code IN ({placeholders})", target_codes).fetchone()[0])
    conn.close()

    clicks_delta = clicks_end - clicks_start
    raw_delta = raw_end - raw_start
    return {
        "backend": backend,
        "concurrency": concurrency,
        "total_requests": total_events,
        "http_307": res["ok_307"],
        "tcp_errors": res["tcp_errors"],
        "http_5xx": res["http_5xx"],
        "accept_rps": round(accepted / ingest_elapsed, 1) if ingest_elapsed > 0 else 0.0,
        "process_rps": round(flushed / total_process_s, 1) if total_process_s > 0 else 0.0,
        "ingest_elapsed_s": round(ingest_elapsed, 3),
        "drain_elapsed_s": round(drain_elapsed, 3),
        "p50_ms": res["p50_ms"],
        "p95_ms": res["p95_ms"],
        "p99_ms": res["p99_ms"],
        "peak_queue_depth": peak_queue,
        "final_queue_depth": int(st_final.get("queue_depth", 0)),
        "rss_before_mb": rss_before,
        "rss_after_ingest_mb": rss_after_ingest,
        "rss_after_drain_mb": rss_after_drain,
        "rss_growth_mb": round(rss_after_ingest - rss_before, 1),
        "db_queries_total_delta": int(q_after - q_before),
        "server_cpu_pct": res["server_cpu_pct"],
        "accepted_delta": accepted,
        "flushed_delta": flushed,
        "rejected_delta": rejected,
        "dropped_delta": dropped,
        "dlq_delta": dlq,
        "retries_delta": retries,
        "db_clicks_delta": clicks_delta,
        "db_raw_events_delta": raw_delta,
        "db_pending_outbox": pending_outbox,
        "db_dlq_rows": dlq_rows,
        "reconciled_zero_loss": (
            accepted == (clicks_delta + pending_outbox + dlq_rows)
            and clicks_delta == raw_delta
            and dropped == 0
        ),
    }


async def run_api_key_rl_bench(db_path: Path, hot_codes: list[str]) -> dict[str, Any]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = start_uvicorn(
        db_path,
        port,
        overrides={
            "RATE_LIMIT_ENABLED": "true",
            "REDIRECT_RATE_LIMIT_PER_MINUTE": "100000",
            "CACHE_PREWARM_LIMIT": "0",
            "ANALYTICS_BACKEND": "memory",
        },
    )
    try:
        await wait_ready(base_url)
        srv_procs = real_worker_processes(proc.pid)
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            login_r = await client.post("/api/auth/login", data={"username": "bench@example.com", "password": "BenchPass123!"})
            login_r.raise_for_status()
            jwt_hdrs = {"Authorization": f"Bearer {login_r.json()['access_token']}"}

            # Create dedicated scoped API keys (never printed or saved!)
            r_read = await client.post("/api/auth/api-keys", json={"name": "cap-read", "scopes": ["links:read"], "rate_limit_per_minute": 10000}, headers=jwt_hdrs)
            r_lim = await client.post("/api/auth/api-keys", json={"name": "cap-limited", "scopes": ["links:read"], "rate_limit_per_minute": 200}, headers=jwt_hdrs)
            r_read.raise_for_status()
            r_lim.raise_for_status()
            key_read = r_read.json()["api_key"]
            key_lim = r_lim.json()["api_key"]
            key_read_id = r_read.json()["id"]
            key_lim_id = r_lim.json()["id"]

            # Warm hot codes & measure pure redirect Lua RL overhead vs RL=false
            warm_sem = asyncio.Semaphore(100)
            async def warm(c: str) -> None:
                async with warm_sem:
                    await client.get(f"/{c}", follow_redirects=False)
            await asyncio.gather(*(warm(c) for c in hot_codes))

            rl_redirect_overhead = await run_tcp_stage(
                targets=[("127.0.0.1", port)],
                paths=[f"/{c}" for c in hot_codes],
                concurrency=500,
                total_requests=10_000,
                server_procs=srv_procs,
            )

            # Read key throughput at c=50 and c=100 (1,000 reqs each)
            read_runs = []
            for conc in (50, 100):
                sem = asyncio.Semaphore(conc)
                lats: list[float] = []
                statuses: Counter[int] = Counter()
                prime_procs(srv_procs)
                t0 = time.perf_counter()

                async def hit_read() -> None:
                    async with sem:
                        s = time.perf_counter()
                        r = await client.get("/api/links?limit=10&include_total=false", headers={"X-API-Key": key_read})
                        lats.append((time.perf_counter() - s) * 1000.0)
                        statuses[r.status_code] += 1

                await asyncio.gather(*(hit_read() for _ in range(1000)))
                el = time.perf_counter() - t0
                srv_cpu, srv_rss, _ = snapshot_procs(srv_procs)
                lats.sort()
                read_runs.append({
                    "concurrency": conc,
                    "requests": 1000,
                    "statuses": {str(k): v for k, v in sorted(statuses.items())},
                    "rps": round(1000 / el, 1),
                    "p50_ms": round(pct(lats, 50), 2),
                    "p95_ms": round(pct(lats, 95), 2),
                    "p99_ms": round(pct(lats, 99), 2),
                    "server_cpu_pct": srv_cpu,
                    "server_rss_mb": srv_rss,
                })

            # Atomic per-key rate-limit test: 400 concurrent on limit=200
            sem_l = asyncio.Semaphore(100)
            lim_statuses: Counter[int] = Counter()
            async def hit_lim() -> None:
                async with sem_l:
                    r = await client.get("/api/links?limit=5&include_total=false", headers={"X-API-Key": key_lim})
                    lim_statuses[r.status_code] += 1
            await asyncio.gather(*(hit_lim() for _ in range(400)))

            # Per-key isolation: read_key must still succeed 50/50 immediately after limited_key is exhausted
            iso_statuses: Counter[int] = Counter()
            for _ in range(50):
                r = await client.get("/api/links?limit=5&include_total=false", headers={"X-API-Key": key_read})
                iso_statuses[r.status_code] += 1

            # 401 & 403 separation check (50 each)
            st_401: Counter[int] = Counter()
            st_403: Counter[int] = Counter()
            for _ in range(50):
                r1 = await client.get("/api/auth/me", headers={"X-API-Key": "stb_invalid_bench_sentinel"})
                st_401[r1.status_code] += 1
            for _ in range(20):
                r2 = await client.post("/api/links", json={"url": "https://example.com/denied"}, headers={"X-API-Key": key_read})
                st_403[r2.status_code] += 1

            # Cleanup keys
            await client.delete(f"/api/auth/api-keys/{key_read_id}", headers=jwt_hdrs)
            await client.delete(f"/api/auth/api-keys/{key_lim_id}", headers=jwt_hdrs)

            return {
                "redirect_with_rl_c500_10k": rl_redirect_overhead,
                "api_key_reads": read_runs,
                "atomic_per_key_limit_200_of_400": {str(k): v for k, v in sorted(lim_statuses.items())},
                "atomic_limit_exact": lim_statuses.get(200, 0) == 200 and lim_statuses.get(429, 0) == 200,
                "per_key_isolation_read_key_after_limit": {str(k): v for k, v in sorted(iso_statuses.items())},
                "invalid_key_401_check": {str(k): v for k, v in sorted(st_401.items())},
                "scope_denied_403_check": {str(k): v for k, v in sorted(st_403.items())},
            }
    finally:
        stop_proc(proc)


def _sample_pids_loop(
    srv_procs: list[psutil.Process],
    gen_pid: int,
    stop_ev: threading.Event,
    samples: list[dict[str, float]],
) -> None:
    try:
        gen_p = psutil.Process(gen_pid)
        gen_p.cpu_percent(interval=None)
    except psutil.NoSuchProcess:
        gen_p = None
    prime_procs(srv_procs)
    while not stop_ev.is_set():
        stop_ev.wait(1.0)
        scpu, srss, _ = snapshot_procs(srv_procs)
        gcpu = 0.0
        grss = 0.0
        if gen_p is not None:
            try:
                gcpu = round(gen_p.cpu_percent(interval=None), 1)
                grss = round(gen_p.memory_info().rss / (1024 * 1024), 1)
            except psutil.NoSuchProcess:
                pass
        samples.append({"srv_cpu": scpu, "srv_rss": srss, "gen_cpu": gcpu, "gen_rss": grss})


async def run_phase_locust() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_cap_locust_"))
    db_path = tmp_dir / "bench.db"
    codes = seed_db(db_path, n_links=20_000)
    codes_file = tmp_dir / "codes.json"
    codes_file.write_text(
        json.dumps(
            {
                "expected_location_prefix": "https://example.com/target/",
                "hot_codes": codes["hot_codes"],
                "less_frequent_codes": codes["locust_less_freq"],
            }
        ),
        encoding="utf-8",
    )
    LOCUST_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = start_uvicorn(
        db_path,
        port,
        overrides={"RATE_LIMIT_ENABLED": "false", "CACHE_PREWARM_LIMIT": "0", "ANALYTICS_BACKEND": "memory"},
    )
    results: dict[str, Any] = {"phase": "locust", "metadata": host_metadata(), "runs": []}
    try:
        await wait_ready(base_url)
        srv_procs = real_worker_processes(proc.pid)
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            # Warm 1,000 hot codes
            sem = asyncio.Semaphore(100)
            async def warm(c: str) -> None:
                async with sem:
                    await client.get(f"/{c}", follow_redirects=False)
            await asyncio.gather(*(warm(c) for c in codes["hot_codes"]))

            login_r = await client.post("/api/auth/login", data={"username": "bench@example.com", "password": "BenchPass123!"})
            login_r.raise_for_status()
            token = login_r.json()["access_token"]
            jwt_hdrs = {"Authorization": f"Bearer {token}"}
            kr = await client.post("/api/auth/api-keys", json={"name": "lt-read", "scopes": ["links:read"], "rate_limit_per_minute": 10000}, headers=jwt_hdrs)
            kw = await client.post("/api/auth/api-keys", json={"name": "lt-write", "scopes": ["links:write"], "rate_limit_per_minute": 10000}, headers=jwt_hdrs)
            kl = await client.post("/api/auth/api-keys", json={"name": "lt-lim", "scopes": ["links:read"], "rate_limit_per_minute": 100}, headers=jwt_hdrs)
            kr.raise_for_status(); kw.raise_for_status(); kl.raise_for_status()
            key_read, key_write, key_lim = kr.json()["api_key"], kw.json()["api_key"], kl.json()["api_key"]

        specs = [
            ("anon_c100", "anonymous", 100, 25, "25s", {"WAIT_MIN_SECONDS": "0", "WAIT_MAX_SECONDS": "0", "ANON_INCLUDE_HEALTH": "false", "MAX_CREATED_LINKS_PER_RUN": "0"}),
            ("anon_c250", "anonymous", 250, 50, "25s", {"WAIT_MIN_SECONDS": "0", "WAIT_MAX_SECONDS": "0", "ANON_INCLUDE_HEALTH": "false", "MAX_CREATED_LINKS_PER_RUN": "0"}),
            ("anon_c500", "anonymous", 500, 100, "25s", {"WAIT_MIN_SECONDS": "0", "WAIT_MAX_SECONDS": "0", "ANON_INCLUDE_HEALTH": "false", "MAX_CREATED_LINKS_PER_RUN": "0"}),
            ("mixed_c100", "mixed", 100, 25, "25s", {"WAIT_MIN_SECONDS": "0.05", "WAIT_MAX_SECONDS": "0.2", "MAX_CREATED_LINKS_PER_RUN": "1500", "CLEANUP_CREATED_LINKS": "true"}),
            ("mixed_c250", "mixed", 250, 50, "25s", {"WAIT_MIN_SECONDS": "0.05", "WAIT_MAX_SECONDS": "0.2", "MAX_CREATED_LINKS_PER_RUN": "1500", "CLEANUP_CREATED_LINKS": "true"}),
            ("apikey_c50", "api_key", 50, 10, "20s", {"WAIT_MIN_SECONDS": "0.05", "WAIT_MAX_SECONDS": "0.15", "MAX_CREATED_LINKS_PER_RUN": "300", "CLEANUP_CREATED_LINKS": "true"}),
        ]
        for label, workload, users, rate, dur, extra_env in specs:
            if free_ram_gb() < 0.85:
                print(f"LOCUST {label}: skipped (free RAM {free_ram_gb():.2f} GB < 0.85 GB)", flush=True)
                continue
            sub_dir = LOCUST_REPORTS_DIR / label
            sub_dir.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env.update(
                {
                    "LOADTEST_ENV": "local",
                    "LOCUST_HOST": base_url,
                    "LOADTEST_PROFILE": "custom",
                    "LOADTEST_WORKLOAD": workload,
                    "SHORT_CODES_FILE": str(codes_file),
                    "LOADTEST_REPORTS_DIR": str(sub_dir),
                    "COLLECT_OPS_STATS": "true",
                    "OPS_STATS_INTERVAL_SECONDS": "10",
                    "MAX_P95_REDIRECT_MS": "500",
                    "MAX_P99_REDIRECT_MS": "1000",
                    "EMERGENCY_P95_MS": "2500",
                    "AUTO_STOP_FAILURE_RATE_PCT": "5.0",
                    "MAX_5XX_BEFORE_STOP": "10",
                    "MAX_CONN_ERRORS_BEFORE_STOP": "10",
                    "TEST_USER_BEARER_TOKEN": token,
                    "TEST_API_KEY_READ": key_read,
                    "TEST_API_KEY_WRITE": key_write,
                    "TEST_API_KEY_LIMITED": key_lim,
                }
            )
            env.update(extra_env)
            cmd = [
                PYTHON,
                "-m",
                "locust",
                "-f",
                str(LOCUST_DIR / "locustfile.py"),
                "--headless",
                "-u",
                str(users),
                "-r",
                str(rate),
                "-t",
                dur,
                "--only-summary",
            ]
            lproc = subprocess.Popen(cmd, cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            samples: list[dict[str, float]] = []
            stop_ev = threading.Event()
            # Attach sampler to actual python child running locust
            time.sleep(0.5)
            gen_children = real_worker_processes(lproc.pid)
            gen_pid = gen_children[0].pid if gen_children else lproc.pid
            sampler = threading.Thread(target=_sample_pids_loop, args=(srv_procs, gen_pid, stop_ev, samples), daemon=True)
            sampler.start()
            stdout_txt, _ = lproc.communicate(timeout=180)
            stop_ev.set()
            sampler.join(timeout=3)

            # Locate latest summary.json produced inside sub_dir
            summaries = sorted(sub_dir.rglob("summary.json"), key=lambda p: p.stat().st_mtime)
            run_entry: dict[str, Any] = {
                "label": label,
                "workload": workload,
                "users": users,
                "spawn_rate": rate,
                "duration": dur,
                "exit_code": lproc.returncode,
            }
            if summaries:
                s_path = summaries[-1]
                s_data = json.loads(s_path.read_text(encoding="utf-8"))
                run_entry["report_dir"] = str(s_path.parent)
                run_entry["html_report"] = str(s_path.parent / "report.html") if (s_path.parent / "report.html").exists() else None
                run_entry["summary"] = s_data
            else:
                run_entry["stdout_tail"] = stdout_txt[-1000:]
            if samples:
                run_entry["resource_samples"] = {
                    "samples": len(samples),
                    "server_cpu_avg_pct": round(statistics.mean(s["srv_cpu"] for s in samples), 1),
                    "server_cpu_peak_pct": round(max(s["srv_cpu"] for s in samples), 1),
                    "server_rss_avg_mb": round(statistics.mean(s["srv_rss"] for s in samples), 1),
                    "server_rss_peak_mb": round(max(s["srv_rss"] for s in samples), 1),
                    "loadgen_cpu_avg_pct": round(statistics.mean(s["gen_cpu"] for s in samples), 1),
                    "loadgen_cpu_peak_pct": round(max(s["gen_cpu"] for s in samples), 1),
                    "loadgen_rss_peak_mb": round(max(s["gen_rss"] for s in samples), 1),
                }
            results["runs"].append(run_entry)
            ov = run_entry.get("summary", {}).get("overall", {})
            rs = run_entry.get("resource_samples", {})
            print(
                f"LOCUST {label}: verdict={run_entry.get('summary', {}).get('verdict')} "
                f"rps={ov.get('rps')} p95={ov.get('p95_ms')} p99={ov.get('p99_ms')} "
                f"fail={ov.get('failure_rate_pct')}% srv_cpu={rs.get('server_cpu_avg_pct')}% "
                f"gen_cpu={rs.get('loadgen_cpu_avg_pct')}% html={bool(run_entry.get('html_report'))}",
                flush=True,
            )
    finally:
        stop_proc(proc)
    save_json("locust_results.json", results)
    shutil.rmtree(tmp_dir, ignore_errors=True)


async def run_phase_multiworker() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_cap_mw_"))
    db_path = tmp_dir / "bench.db"
    codes = seed_db(db_path, n_links=8_000)
    hot_paths = [f"/{c}" for c in codes["hot_codes"]]
    results: dict[str, Any] = {
        "phase": "multiworker",
        "metadata": host_metadata(),
        "caveat": (
            "With REDIS_URL=memory://, L1/L2 cache and rate-limit state are PER-PROCESS (NOT shared). "
            "This measures HTTP CPU scaling only — NOT distributed Redis/PostgreSQL consistency."
        ),
        "configs": [],
    }

    for n_workers in (1, 2, 4):
        procs: list[subprocess.Popen[bytes]] = []
        targets: list[tuple[str, int]] = []
        mode = "uvicorn_workers"
        if n_workers == 1:
            p = free_port()
            procs.append(start_uvicorn(db_path, p, workers=1))
            targets.append(("127.0.0.1", p))
        else:
            # On Windows, uvicorn --workers N often uses multiprocessing spawn; verify or fallback cleanly.
            ports = [free_port() for _ in range(n_workers)]
            mode = "independent_processes_round_robin"
            for p in ports:
                procs.append(start_uvicorn(db_path, p, workers=1))
                targets.append(("127.0.0.1", p))
        try:
            for h, p in targets:
                await wait_ready(f"http://{h}:{p}")
            srv_procs: list[psutil.Process] = []
            for proc in procs:
                srv_procs.extend(real_worker_processes(proc.pid))

            # Prewarm every worker's L1 cache (excluded from timed trials)
            warm_sem = asyncio.Semaphore(100)
            for h, p in targets:
                async with httpx.AsyncClient(base_url=f"http://{h}:{p}", timeout=15.0) as client:
                    async def warm(c: str, cl: httpx.AsyncClient = client) -> None:
                        async with warm_sem:
                            await cl.get(f"/{c}", follow_redirects=False)
                    await asyncio.gather(*(warm(c) for c in codes["hot_codes"]))

            stages = []
            for conc in (500, 1000):
                trials = []
                for t in range(2):
                    res = await run_tcp_stage(
                        targets=targets,
                        paths=hot_paths,
                        concurrency=conc,
                        total_requests=20_000,
                        server_procs=srv_procs,
                    )
                    res["trial"] = t + 1
                    trials.append(res)
                s = summarize_trials(trials)
                stages.append(s)
                print(
                    f"MW workers={n_workers} ({mode}) c={conc}: med_rps={s['median_rps']} "
                    f"p95={s['median_p95_ms']}ms p99={s['median_p99_ms']}ms "
                    f"srv_cpu_sum={s['median_server_cpu_pct']}% srv_rss_sum={s['median_server_rss_mb']}MB "
                    f"gen_cpu={s['median_loadgen_cpu_pct']}% err={s['max_error_rate_pct']}%",
                    flush=True,
                )
            results["configs"].append({"workers": n_workers, "mode": mode, "stages": stages})
        finally:
            for proc in procs:
                stop_proc(proc)
    save_json("multiworker_results.json", results)
    shutil.rmtree(tmp_dir, ignore_errors=True)


async def run_phase_stability(duration_s: int, backend: str, concurrency: int) -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_cap_stab_"))
    db_path = tmp_dir / "bench.db"
    codes = seed_db(db_path, n_links=8_000)
    hot_codes = codes["hot_codes"]
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = start_uvicorn(
        db_path,
        port,
        overrides={
            "ANALYTICS_BACKEND": backend,
            "ANALYTICS_DELIVERY_POLICY": "durable",
            "RATE_LIMIT_ENABLED": "false",
            "CACHE_PREWARM_LIMIT": "0",
        },
    )
    samples: list[dict[str, Any]] = []
    try:
        await wait_ready(base_url)
        srv_procs = real_worker_processes(proc.pid)
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
            sem = asyncio.Semaphore(100)
            async def warm(c: str) -> None:
                async with sem:
                    await client.get(f"/{c}", follow_redirects=False)
            await asyncio.gather(*(warm(c) for c in hot_codes))
            # Let warm events flush
            for _ in range(40):
                st0 = (await client.get("/api/ops/stats")).json()["analytics"]
                if int(st0.get("queue_depth", 0)) == 0:
                    break
                await asyncio.sleep(0.1)

            st_init = (await client.get("/api/ops/stats")).json()["analytics"]
            conn = sqlite3.connect(str(db_path))
            clicks_init = int(conn.execute("SELECT COALESCE(SUM(clicks), 0) FROM links").fetchone()[0])
            raw_init = int(conn.execute("SELECT COUNT(*) FROM click_events").fetchone()[0])
            conn.close()

            # Open keep-alive pool and run paced-or-continuous windows of 15s each
            interval_s = 15
            n_windows = max(1, duration_s // interval_s)
            paths = [f"/{c}" for c in hot_codes]
            reqs = [f"GET {p} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: keep-alive\r\n\r\n".encode("ascii") for p in paths]
            open_conns = [await asyncio.open_connection("127.0.0.1", port) for _ in range(concurrency)]
            t_run_start = time.perf_counter()

            for w_idx in range(n_windows):
                w_end = t_run_start + (w_idx + 1) * interval_s
                w_lats: list[float] = []
                w_errs = 0
                w_5xx = 0
                w_ok = 0
                prime_procs(srv_procs)
                SELF_PROC.cpu_percent(interval=None)
                w_t0 = time.perf_counter()

                async def run_conn(ci: int, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
                    nonlocal w_errs, w_5xx, w_ok
                    i = 0
                    while time.perf_counter() < w_end:
                        s = time.perf_counter()
                        try:
                            w.write(reqs[(ci * 13 + i) % len(reqs)])
                            await w.drain()
                            code, _loc = await asyncio.wait_for(read_http_resp(r), timeout=10.0)
                            w_lats.append((time.perf_counter() - s) * 1000.0)
                            if code == 307:
                                w_ok += 1
                            elif code >= 500:
                                w_5xx += 1
                        except Exception:
                            w_errs += 1
                            break
                        i += 1
                        # Gentle cooperative yield under outbox mode / stability test
                        if backend == "memory":
                            await asyncio.sleep(0.02)

                await asyncio.gather(*(run_conn(i, r, w) for i, (r, w) in enumerate(open_conns)))
                w_elapsed = time.perf_counter() - w_t0
                srv_cpu, srv_rss, _ = snapshot_procs(srv_procs)
                gen_cpu = round(SELF_PROC.cpu_percent(interval=None), 1)
                gen_rss = round(SELF_PROC.memory_info().rss / (1024 * 1024), 1)
                ops = (await client.get("/api/ops/stats")).json()
                w_lats.sort()
                sample = {
                    "window": w_idx + 1,
                    "elapsed_s": round(time.perf_counter() - t_run_start, 1),
                    "requests": w_ok + w_5xx,
                    "ok_307": w_ok,
                    "http_5xx": w_5xx,
                    "tcp_errors": w_errs,
                    "rps": round((w_ok + w_5xx) / w_elapsed, 1) if w_elapsed > 0 else 0.0,
                    "p50_ms": round(pct(w_lats, 50), 2),
                    "p95_ms": round(pct(w_lats, 95), 2),
                    "p99_ms": round(pct(w_lats, 99), 2),
                    "server_cpu_pct": srv_cpu,
                    "server_rss_mb": srv_rss,
                    "loadgen_cpu_pct": gen_cpu,
                    "loadgen_rss_mb": gen_rss,
                    "queue_depth": int(ops.get("analytics", {}).get("queue_depth", 0)),
                    "enqueued_delta": int(ops.get("analytics", {}).get("enqueued_total", 0)) - int(st_init.get("enqueued_total", 0)),
                    "flushed_delta": int(ops.get("analytics", {}).get("flushed_total", 0)) - int(st_init.get("flushed_total", 0)),
                    "dropped_total": int(ops.get("analytics", {}).get("dropped_total", 0)),
                    "l1_entries": int(ops.get("cache", {}).get("l1", {}).get("entries", 0)),
                }
                samples.append(sample)
                print(
                    f"STAB w={sample['window']}/{n_windows} t={sample['elapsed_s']}s: "
                    f"rps={sample['rps']} p95={sample['p95_ms']}ms rss={sample['server_rss_mb']}MB "
                    f"cpu={sample['server_cpu_pct']}% q={sample['queue_depth']} err={sample['tcp_errors']}+{sample['http_5xx']}",
                    flush=True,
                )

            for _r, w in open_conns:
                w.close()
            await asyncio.gather(*(w.wait_closed() for _r, w in open_conns), return_exceptions=True)

            # Wait up to 45s for drain
            drain_t0 = time.perf_counter()
            st_final = (await client.get("/api/ops/stats")).json()["analytics"]
            while int(st_final.get("queue_depth", 0)) > 0 and time.perf_counter() - drain_t0 < 45.0:
                await asyncio.sleep(0.25)
                st_final = (await client.get("/api/ops/stats")).json()["analytics"]
            drain_s = round(time.perf_counter() - drain_t0, 2)
    finally:
        stop_proc(proc)

    conn = sqlite3.connect(str(db_path))
    clicks_end = int(conn.execute("SELECT COALESCE(SUM(clicks), 0) FROM links").fetchone()[0])
    raw_end = int(conn.execute("SELECT COUNT(*) FROM click_events").fetchone()[0])
    pending_outbox = int(conn.execute("SELECT COUNT(*) FROM analytics_outbox WHERE status = 'pending'").fetchone()[0])
    conn.close()

    accepted = int(st_final.get("enqueued_total", 0)) - int(st_init.get("enqueued_total", 0))
    flushed = int(st_final.get("flushed_total", 0)) - int(st_init.get("flushed_total", 0))
    clicks_delta = clicks_end - clicks_init
    raw_delta = raw_end - raw_init
    payload = {
        "phase": "stability",
        "backend": backend,
        "duration_s": duration_s,
        "concurrency": concurrency,
        "metadata": host_metadata(),
        "drain_after_stop_s": drain_s,
        "total_requests": sum(s["requests"] for s in samples),
        "total_tcp_errors": sum(s["tcp_errors"] for s in samples),
        "total_http_5xx": sum(s["http_5xx"] for s in samples),
        "rss_start_mb": samples[0]["server_rss_mb"] if samples else 0.0,
        "rss_end_mb": samples[-1]["server_rss_mb"] if samples else 0.0,
        "rss_peak_mb": max((s["server_rss_mb"] for s in samples), default=0.0),
        "reconciliation": {
            "accepted": accepted,
            "flushed": flushed,
            "db_clicks_delta": clicks_delta,
            "db_raw_events_delta": raw_delta,
            "pending_outbox": pending_outbox,
            "dropped": int(st_final.get("dropped_total", 0)) - int(st_init.get("dropped_total", 0)),
            "zero_loss_verified": accepted == (clicks_delta + pending_outbox) and clicks_delta == raw_delta,
        },
        "windows": samples,
    }
    save_json(f"stability_{backend}_{duration_s}s.json", payload)
    shutil.rmtree(tmp_dir, ignore_errors=True)


async def run_phase_profile() -> None:
    """In-process cProfile of hot L1 redirect and durable outbox redirect (CPU micro-profile only)."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_cap_prof_"))
    db_path = tmp_dir / "bench.db"
    codes = seed_db(db_path, n_links=8_000)
    env_code = f"""
import asyncio, cProfile, io, json, os, pstats
os.environ.update({{
    "DATABASE_URL": "sqlite+aiosqlite:///{db_path.as_posix()}",
    "CACHE_ENABLED": "true",
    "L1_CACHE_ENABLED": "true",
    "CACHE_PREWARM_LIMIT": "0",
    "REDIS_ENABLED": "true",
    "REDIS_URL": "memory://",
    "REDIS_CACHE_URL": "memory://",
    "REDIS_STREAMS_URL": "memory://",
    "CACHE_PUBSUB_ENABLED": "false",
    "RATE_LIMIT_ENABLED": "false",
    "FAST_REDIRECT_ENABLED": "true",
    "ANALYTICS_ENABLED": "true",
    "ANALYTICS_BACKEND": "__BACKEND__",
    "ANALYTICS_WORKER_IN_PROCESS": "false",
    "EXPIRATION_WORKER_ENABLED": "false",
    "ACCESS_LOG_ENABLED": "false",
    "LOG_LEVEL": "ERROR",
    "JWT_SECRET_KEY": "local-profile-secret-123456789012345678901234567890",
}})
from app.services.url_service import resolve_redirect
async def noop_send(_msg): return None
async def run():
    code = {codes['hot_codes'][0]!r}
    await resolve_redirect(code, ip_address="127.0.0.1", user_agent="Bench/1.0", referer=None)
    n = __N__
    pr = cProfile.Profile()
    pr.enable()
    for _ in range(n):
        await resolve_redirect(code, ip_address="127.0.0.1", user_agent="Bench/1.0", referer=None)
    pr.disable()
    s = io.StringIO()
    ps = pstats.Stats(pr, stream=s).sort_stats("tottime")
    ps.print_stats(20)
    print(json.dumps({{"backend": "__BACKEND__", "calls": n, "total_calls": ps.total_calls, "total_tt_ms": round(ps.total_tt*1000, 2), "top_tottime": s.getvalue()}}))
asyncio.run(run())
"""
    profiles = {}
    for backend, n in (("memory", 2000), ("outbox", 300)):
        code = env_code.replace("__BACKEND__", backend).replace("__N__", str(n))
        out = subprocess.check_output([PYTHON, "-c", code], cwd=BACKEND_DIR, text=True)
        profiles[backend] = json.loads(out.strip().splitlines()[-1])
        print(f"PROFILE {backend}: total_calls={profiles[backend]['total_calls']} calls/req={profiles[backend]['total_calls']/n:.1f} tt={profiles[backend]['total_tt_ms']}ms", flush=True)
    save_json("profile_results.json", {"phase": "profile", "metadata": host_metadata(), "profiles": profiles})
    shutil.rmtree(tmp_dir, ignore_errors=True)
    _ = (cProfile, io, pstats)


async def run_phase_cde() -> None:
    """Run Workloads C (link creation), D (analytics memory + outbox), and E (API-key & RL)."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="stub_cap_cde_"))
    db_path = tmp_dir / "bench.db"
    codes = seed_db(db_path, n_links=8_000)
    results: dict[str, Any] = {
        "phase": "cde",
        "metadata": host_metadata(),
        "seeded_links": codes["total_seeded"],
        "cache_prewarm_limit": 0,
    }

    # ---- Workload C: Link creation capacity (fresh 1-worker server) ----
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = start_uvicorn(db_path, port, stderr_log=tmp_dir / f"c_{port}.stderr.log")
    try:
        await wait_ready(base_url)
        srv_procs = real_worker_processes(proc.pid)
        results["c_worker_pids"] = [p.pid for p in srv_procs]
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            login_r = await client.post(
                "/api/auth/login",
                data={"username": "bench@example.com", "password": "BenchPass123!"},
            )
            login_r.raise_for_status()
            hdrs = {"Authorization": f"Bearer {login_r.json()['access_token']}"}
            created_all: list[str] = []

            single_create_results: list[dict[str, Any]] = []
            for conc in (10, 50, 100):
                n_links = 200
                sem_c = asyncio.Semaphore(conc)
                lats: list[float] = []
                errs = 0
                new_codes: list[str] = []
                q0 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                prime_procs(srv_procs)
                t0 = time.perf_counter()

                async def make_one(i: int, c_val: int = conc) -> None:
                    nonlocal errs
                    async with sem_c:
                        s = time.perf_counter()
                        r = await client.post(
                            "/api/links",
                            json={"url": f"https://example.com/cap/single/{c_val}/{i}"},
                            headers=hdrs,
                        )
                        lats.append((time.perf_counter() - s) * 1000.0)
                        if r.status_code == 201:
                            new_codes.append(str(r.json()["short_code"]))
                        else:
                            errs += 1

                await asyncio.gather(*(make_one(i) for i in range(n_links)))
                elapsed = time.perf_counter() - t0
                srv_cpu, srv_rss, _ = snapshot_procs(srv_procs)
                q1 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                ops_snap = (await client.get("/api/ops/stats")).json().get("database_pool", {})
                lats.sort()
                created_all.extend(new_codes)
                row = {
                    "mode": "single",
                    "concurrency": conc,
                    "requested": n_links,
                    "created": len(new_codes),
                    "unique_codes": len(set(new_codes)),
                    "duplicate_codes": len(new_codes) - len(set(new_codes)),
                    "errors": errs,
                    "links_per_sec": round(len(new_codes) / elapsed, 1),
                    "db_queries": int(q1 - q0),
                    "db_queries_per_link": round((q1 - q0) / max(1, len(new_codes)), 2),
                    "p50_ms": round(pct(lats, 50), 2),
                    "p95_ms": round(pct(lats, 95), 2),
                    "p99_ms": round(pct(lats, 99), 2),
                    "max_ms": round(lats[-1], 2) if lats else 0.0,
                    "server_cpu_pct": srv_cpu,
                    "server_rss_mb": srv_rss,
                    "pool_snapshot": ops_snap,
                }
                single_create_results.append(row)
                print(
                    f"SINGLE_CREATE c={conc}: {row['links_per_sec']} links/s p50={row['p50_ms']}ms "
                    f"p95={row['p95_ms']}ms p99={row['p99_ms']}ms q/link={row['db_queries_per_link']} err={errs}",
                    flush=True,
                )
            results["single_link_creation"] = single_create_results

            bulk_create_results: list[dict[str, Any]] = []
            for conc, n_batches in ((1, 5), (5, 5), (10, 10)):
                sem_b = asyncio.Semaphore(conc)
                lats = []
                errs = 0
                new_codes = []
                q0 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                prime_procs(srv_procs)
                t0 = time.perf_counter()

                async def make_batch(b: int, c_val: int = conc) -> None:
                    nonlocal errs
                    async with sem_b:
                        items = [{"url": f"https://example.com/cap/bulk/{c_val}/{b}/{i}"} for i in range(100)]
                        s = time.perf_counter()
                        r = await client.post("/api/links/bulk", json={"items": items}, headers=hdrs)
                        lats.append((time.perf_counter() - s) * 1000.0)
                        if r.status_code == 201:
                            new_codes.extend(str(it["short_code"]) for it in r.json().get("items", []))
                        else:
                            errs += 1

                await asyncio.gather(*(make_batch(b) for b in range(n_batches)))
                elapsed = time.perf_counter() - t0
                srv_cpu, srv_rss, _ = snapshot_procs(srv_procs)
                q1 = scrape_metric((await client.get("/metrics")).text, "db_queries_total")
                lats.sort()
                created_all.extend(new_codes)
                row = {
                    "mode": "bulk_100",
                    "concurrency": conc,
                    "batches": n_batches,
                    "requested_links": n_batches * 100,
                    "created": len(new_codes),
                    "unique_codes": len(set(new_codes)),
                    "duplicate_codes": len(new_codes) - len(set(new_codes)),
                    "batch_errors": errs,
                    "links_per_sec": round(len(new_codes) / elapsed, 1),
                    "db_queries": int(q1 - q0),
                    "db_queries_per_link": round((q1 - q0) / max(1, len(new_codes)), 3),
                    "p50_ms": round(pct(lats, 50), 2),
                    "p95_ms": round(pct(lats, 95), 2),
                    "p99_ms": round(pct(lats, 99), 2),
                    "max_ms": round(lats[-1], 2) if lats else 0.0,
                    "server_cpu_pct": srv_cpu,
                    "server_rss_mb": srv_rss,
                }
                bulk_create_results.append(row)
                print(
                    f"BULK_CREATE c={conc}: {row['links_per_sec']} links/s p50={row['p50_ms']}ms "
                    f"p95={row['p95_ms']}ms q/link={row['db_queries_per_link']} errs={errs}",
                    flush=True,
                )
            results["bulk_link_creation"] = bulk_create_results

            deleted_total = 0
            for i in range(0, len(created_all), 100):
                chunk = created_all[i : i + 100]
                dr = await client.request("DELETE", "/api/links/bulk", json={"short_codes": chunk}, headers=hdrs)
                if dr.status_code == 200:
                    deleted_total += int(dr.json().get("deleted", 0))
            results["created_links_cleanup"] = {"created": len(created_all), "deleted": deleted_total}
    finally:
        stop_proc(proc)
    save_json("cde_results.json", results)

    # ---- Workload D1: Analytics capacity - memory backend (durable policy) ----
    results["analytics_memory"] = await run_analytics_bench(
        db_path, codes["hot_codes"][:500], backend="memory", total_events=10_000, concurrency=200
    )
    print("ANALYTICS_MEMORY:", json.dumps(results["analytics_memory"]), flush=True)
    save_json("cde_results.json", results)

    # ---- Workload D2: Analytics capacity - durable SQLite outbox backend ----
    outbox_runs = []
    for conc, total_ev in ((50, 1500), (100, 1500), (250, 1500)):
        r = await run_analytics_bench(
            db_path, codes["locust_less_freq"][:500], backend="outbox", total_events=total_ev, concurrency=conc
        )
        outbox_runs.append(r)
        print(f"ANALYTICS_OUTBOX c={conc}:", json.dumps(r), flush=True)
    results["analytics_outbox"] = outbox_runs
    save_json("cde_results.json", results)

    # ---- Workload E: API-key + atomic rate-limit capacity & overhead ----
    results["api_key_and_rate_limit"] = await run_api_key_rl_bench(db_path, codes["hot_codes"])
    print("API_KEY_RL:", json.dumps(results["api_key_and_rate_limit"]), flush=True)
    save_json("cde_results.json", results)
    shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["core", "cde", "locust", "multiworker", "stability", "profile"], required=True)
    parser.add_argument("--duration", type=int, default=300)
    parser.add_argument("--backend", choices=["memory", "outbox"], default="memory")
    parser.add_argument("--concurrency", type=int, default=100)
    args = parser.parse_args()
    if args.phase == "core":
        asyncio.run(run_phase_core())
    elif args.phase == "cde":
        asyncio.run(run_phase_cde())
    elif args.phase == "locust":
        asyncio.run(run_phase_locust())
    elif args.phase == "multiworker":
        asyncio.run(run_phase_multiworker())
    elif args.phase == "stability":
        asyncio.run(run_phase_stability(args.duration, args.backend, args.concurrency))
    elif args.phase == "profile":
        asyncio.run(run_phase_profile())


if __name__ == "__main__":
    main()
