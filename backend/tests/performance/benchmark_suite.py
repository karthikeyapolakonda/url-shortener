"""Reproducible 100,000-URL benchmark suite (Locust headless + psutil + SQL query telemetry).

Measures:
  - URL creation throughput & latency (POST /api/links)
  - 100,000-record redirect performance: DB-only vs Cache-enabled (L1 + memory Redis fallback)
  - Popular (Zipf) vs Random URL access across 100,000 stored rows
  - Concurrency sweep: 50, 100, 200, 500 VUs via Locust headless
  - Exact SQL query counts (db_queries_total), cache hit ratio, CPU%, and RSS memory (MB)
"""

from __future__ import annotations

import asyncio
import csv
import json
import os
import secrets
import shutil
import sqlite3
import string
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import psutil

BACKEND_DIR = Path(__file__).resolve().parents[2]
BENCH_DIR = BACKEND_DIR / "benchmarks"
LOCUSTFILE = Path(__file__).resolve().parent / "locustfile.py"
PYTHON = sys.executable

TOTAL_RECORDS = 100_000
SAMPLE_CODES = 5_000
NUM_USERS = 10
_ALPHABET = string.ascii_letters + string.digits


def _gen_unique_codes(count: int, length: int = 7) -> list[str]:
    codes: set[str] = set()
    rng = secrets.SystemRandom()
    while len(codes) < count:
        batch_need = count - len(codes)
        for _ in range(batch_need):
            codes.add("".join(rng.choice(_ALPHABET) for _ in range(length)))
    return list(codes)


def prepare_100k_db(db_path: Path, seed_json_path: Path) -> list[str]:
    if db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    subprocess.run([PYTHON, "-m", "alembic", "upgrade", "head"], cwd=BACKEND_DIR, env=env, check=True)

    t0 = time.perf_counter()
    # Create users via synchronous sqlite3 with same schema, using real Argon2 hashes only for test login
    from pwdlib import PasswordHash

    pw_hash = PasswordHash.recommended().hash("BenchPassword123!")
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    user_rows = [(f"bench_user_{i}@example.com", pw_hash, 1) for i in range(NUM_USERS)]
    conn.executemany("INSERT INTO users (email, hashed_password, is_active) VALUES (?, ?, ?)", user_rows)
    user_ids = [row[0] for row in conn.execute("SELECT id FROM users ORDER BY id").fetchall()]

    codes = _gen_unique_codes(TOTAL_RECORDS, 7)
    link_rows = [
        (user_ids[i % len(user_ids)], code, f"https://example.com/resource/{i}/details", None, 0, 1)
        for i, code in enumerate(codes)
    ]
    conn.executemany(
        "INSERT INTO links (owner_id, short_code, original_url, expires_at, clicks, is_active) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        link_rows,
    )
    conn.commit()
    conn.execute("PRAGMA synchronous=NORMAL")
    row_count = conn.execute("SELECT COUNT(*) FROM links").fetchone()[0]
    conn.close()
    print(f"Seeded {row_count:,} URL rows and {len(user_ids)} users in {time.perf_counter() - t0:.2f}s")

    # Select representative sample for Zipf hot access + random reads
    sample = codes[:SAMPLE_CODES]
    seed_json_path.write_text(json.dumps({"codes": sample, "tokens": []}), encoding="utf-8")
    return sample


def fetch_tokens(base_url: str, seed_json_path: Path) -> None:
    tokens: list[str] = []
    with httpx.Client(base_url=base_url, timeout=15.0) as client:
        for i in range(NUM_USERS):
            r = client.post(
                "/api/auth/login",
                data={"username": f"bench_user_{i}@example.com", "password": "BenchPassword123!"},
            )
            r.raise_for_status()
            tokens.append(r.json()["access_token"])
    data = json.loads(seed_json_path.read_text(encoding="utf-8"))
    data["tokens"] = tokens
    seed_json_path.write_text(json.dumps(data), encoding="utf-8")


def start_server(
    *,
    db_path: Path,
    port: int,
    cache_enabled: bool,
    redis_enabled: bool,
    log_prefix: str,
) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "BASE_URL": f"http://127.0.0.1:{port}",
            "CACHE_ENABLED": "true" if cache_enabled else "false",
            "L1_CACHE_ENABLED": "true" if cache_enabled else "false",
            "REDIS_ENABLED": "true" if redis_enabled else "false",
            "REDIS_URL": "memory://",
            "RATE_LIMIT_ENABLED": "false",
            "METRICS_ENABLED": "true",
            "OPS_STATS_ENABLED": "true",
            "DB_QUERY_METRICS_ENABLED": "true",
            "ACCESS_LOG_ENABLED": "false",
            "LOG_LEVEL": "WARNING",
            "ANALYTICS_BATCH_SIZE": "500",
            "ANALYTICS_FLUSH_INTERVAL_MS": "250",
            "ANALYTICS_QUEUE_MAX_SIZE": "200000",
            "SQLITE_BUSY_TIMEOUT_MS": "15000",
            "EXPIRATION_WORKER_ENABLED": "true",
            "JWT_SECRET_KEY": "benchmark-secret-key-not-for-production-use-123456",
        }
    )
    out = open(BENCH_DIR / f"{log_prefix}_out.log", "w", encoding="utf-8")
    err = open(BENCH_DIR / f"{log_prefix}_err.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            PYTHON,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
            "--backlog",
            "4096",
        ],
        cwd=BACKEND_DIR,
        env=env,
        stdout=out,
        stderr=err,
        text=True,
    )
    for _ in range(50):
        time.sleep(0.2)
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health/live", timeout=1.5)
            if r.status_code == 200:
                return proc
        except Exception:
            pass
    proc.terminate()
    raise RuntimeError(f"Server on port {port} failed to start")


def _resolve_target_process(pid: int) -> psutil.Process:
    """On Windows venvs, python.exe spawns a child worker; track the real server process."""
    proc = psutil.Process(pid)
    children = proc.children(recursive=True)
    if children:
        return max(children, key=lambda c: c.memory_info().rss)
    return proc


def _sample_process(pid: int, stop_event: threading.Event, samples: list[tuple[float, float]]) -> None:
    try:
        p = _resolve_target_process(pid)
        p.cpu_percent(interval=None)
        while not stop_event.is_set():
            time.sleep(0.5)
            try:
                cpu = p.cpu_percent(interval=None)
                rss_mb = p.memory_info().rss / (1024 * 1024)
                samples.append((cpu, rss_mb))
            except psutil.NoSuchProcess:
                break
    except Exception:
        pass


def get_ops_stats(base_url: str) -> dict[str, Any]:
    return httpx.get(f"{base_url}/api/ops/stats", timeout=10.0).json()


def run_locust_case(
    *,
    label: str,
    base_url: str,
    server_pid: int,
    seed_json_path: Path,
    mode: str,
    users: int,
    run_time: str = "8s",
) -> dict[str, Any]:
    before_ops = get_ops_stats(base_url)
    csv_prefix = BENCH_DIR / f"locust_{label}"
    env = os.environ.copy()
    env["SHORT_CODES_FILE"] = str(seed_json_path)
    env["LOCUST_MODE"] = mode

    samples: list[tuple[float, float]] = []
    stop_evt = threading.Event()
    sampler = threading.Thread(target=_sample_process, args=(server_pid, stop_evt, samples), daemon=True)
    sampler.start()

    spawn_rate = max(10, min(users, 100))
    cmd = [
        PYTHON,
        "-m",
        "locust",
        "-f",
        str(LOCUSTFILE),
        "--headless",
        "--host",
        base_url,
        "-u",
        str(users),
        "-r",
        str(spawn_rate),
        "-t",
        run_time,
        "--only-summary",
        "--csv",
        str(csv_prefix),
    ]
    subprocess.run(cmd, cwd=BACKEND_DIR, env=env, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    stop_evt.set()
    sampler.join(timeout=2.0)

    after_ops = get_ops_stats(base_url)

    stats_csv = Path(f"{csv_prefix}_stats.csv")
    row_agg: dict[str, str] = {}
    if stats_csv.exists():
        with stats_csv.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("Name") == "Aggregated":
                    row_agg = row
                    break

    total_reqs = int(float(row_agg.get("Request Count", 0) or 0))
    failures = int(float(row_agg.get("Failure Count", 0) or 0))
    rps = float(row_agg.get("Requests/s", 0) or 0)
    err_pct = (failures / total_reqs * 100.0) if total_reqs else 0.0

    # Delta DB queries and cache hits
    q_before = before_ops["database_queries"]
    q_after = after_ops["database_queries"]
    q_delta = {k: q_after.get(k, 0) - q_before.get(k, 0) for k in q_after}

    l1_b, l1_a = before_ops["cache"]["l1"], after_ops["cache"]["l1"]
    l1_hits_d = (l1_a["hits"] + l1_a["negative_hits"]) - (l1_b["hits"] + l1_b["negative_hits"])
    l1_miss_d = l1_a["misses"] - l1_b["misses"]
    l1_total_d = l1_hits_d + l1_miss_d
    cache_hit_pct = (l1_hits_d / l1_total_d * 100.0) if l1_total_d else 0.0

    avg_cpu = sum(s[0] for s in samples) / len(samples) if samples else 0.0
    max_rss = max((s[1] for s in samples), default=0.0)

    res = {
        "label": label,
        "mode": mode,
        "users": users,
        "requests": total_reqs,
        "failures": failures,
        "error_rate_pct": round(err_pct, 3),
        "rps": round(rps, 1),
        "avg_ms": round(float(row_agg.get("Average Response Time", 0) or 0), 2),
        "p50_ms": round(float(row_agg.get("50%", 0) or 0), 2),
        "p90_ms": round(float(row_agg.get("90%", 0) or 0), 2),
        "p95_ms": round(float(row_agg.get("95%", 0) or 0), 2),
        "p99_ms": round(float(row_agg.get("99%", 0) or 0), 2),
        "max_ms": round(float(row_agg.get("Max Response Time", 0) or 0), 2),
        "cache_hit_pct": round(cache_hit_pct, 2),
        "db_queries_delta": q_delta,
        "db_selects_per_req": round(q_delta.get("SELECT", 0) / total_reqs, 4) if total_reqs else 0.0,
        "avg_cpu_pct": round(avg_cpu, 1),
        "peak_rss_mb": round(max_rss, 1),
    }
    print(
        f"[{label:<24}] u={users:<4} rps={res['rps']:>8.1f}  "
        f"p50={res['p50_ms']:>6.1f}ms p95={res['p95_ms']:>6.1f}ms p99={res['p99_ms']:>6.1f}ms "
        f"err={res['error_rate_pct']:>5.2f}% cache={res['cache_hit_pct']:>6.2f}% "
        f"db_sel={q_delta.get('SELECT', 0):<7} cpu={res['avg_cpu_pct']:>5.1f}% rss={res['peak_rss_mb']:>5.1f}MB"
    )
    return res


def stop_server(proc: subprocess.Popen[str]) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def main() -> None:
    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    base_db = BENCH_DIR / "bench_100k_base.db"
    db_only_copy = BENCH_DIR / "bench_100k_dbonly.db"
    cached_copy = BENCH_DIR / "bench_100k_cached.db"
    seed_json = BENCH_DIR / "seed_100k.json"

    prepare_100k_db(base_db, seed_json)
    shutil.copy2(base_db, db_only_copy)
    shutil.copy2(base_db, cached_copy)

    all_results: list[dict[str, Any]] = []

    # 1. DB-only benchmark (cache disabled, Redis disabled) on port 8021
    print("\n=== Phase 1: DB-Only Redirect Benchmark (100,000 URL records, cache OFF, :8021) ===")
    srv_db = start_server(
        db_path=db_only_copy,
        port=8021,
        cache_enabled=False,
        redis_enabled=False,
        log_prefix="dbonly",
    )
    try:
        fetch_tokens("http://127.0.0.1:8021", seed_json)
        for u in (50, 100, 200, 500):
            all_results.append(
                run_locust_case(
                    label=f"db_only_zipf_{u}",
                    base_url="http://127.0.0.1:8021",
                    server_pid=srv_db.pid,
                    seed_json_path=seed_json,
                    mode="redirect_zipf",
                    users=u,
                    run_time="8s",
                )
            )
    finally:
        stop_server(srv_db)

    # 2. Cache-enabled benchmark (L1 + memory Redis fallback) on port 8022
    print("\n=== Phase 2: Cache-Enabled Benchmark (100,000 URL records, L1+L2 ON, :8022) ===")
    srv_cache = start_server(
        db_path=cached_copy,
        port=8022,
        cache_enabled=True,
        redis_enabled=True,
        log_prefix="cached",
    )
    try:
        fetch_tokens("http://127.0.0.1:8022", seed_json)
        # Warm Zipf hot set briefly so steady-state hit rate is measured cleanly
        run_locust_case(
            label="warmup_ignore",
            base_url="http://127.0.0.1:8022",
            server_pid=srv_cache.pid,
            seed_json_path=seed_json,
            mode="redirect_zipf",
            users=50,
            run_time="4s",
        )
        for u in (50, 100, 200, 500):
            all_results.append(
                run_locust_case(
                    label=f"cached_zipf_{u}",
                    base_url="http://127.0.0.1:8022",
                    server_pid=srv_cache.pid,
                    seed_json_path=seed_json,
                    mode="redirect_zipf",
                    users=u,
                    run_time="8s",
                )
            )
        all_results.append(
            run_locust_case(
                label="cached_random_200",
                base_url="http://127.0.0.1:8022",
                server_pid=srv_cache.pid,
                seed_json_path=seed_json,
                mode="redirect_random",
                users=200,
                run_time="8s",
            )
        )
        all_results.append(
            run_locust_case(
                label="create_urls_50",
                base_url="http://127.0.0.1:8022",
                server_pid=srv_cache.pid,
                seed_json_path=seed_json,
                mode="create",
                users=50,
                run_time="8s",
            )
        )
        # Verify final ops stats & analytics drain
        final_ops = get_ops_stats("http://127.0.0.1:8022")
        final_metrics = httpx.get("http://127.0.0.1:8022/metrics", timeout=10.0).text
    finally:
        stop_server(srv_cache)

    # Save structured report
    report = {
        "environment": {
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "cpu_count_logical": psutil.cpu_count(logical=True),
            "memory_total_gb": round(psutil.virtual_memory().total / (1024**3), 1),
            "database": "SQLite WAL (100,000 seeded links)",
            "cache": "In-process L1 LRU+TTL + InMemoryRedis L2 (memory://)",
            "load_generator": "Locust 2.48.0 headless",
        },
        "total_records": TOTAL_RECORDS,
        "sample_codes": SAMPLE_CODES,
        "results": all_results,
        "final_ops_stats": final_ops,
        "has_prometheus_metrics": "http_requests_total" in final_metrics and "db_queries_total" in final_metrics,
    }
    report_path = BENCH_DIR / "benchmark_100k_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved full 100K benchmark report to {report_path}")

    # Clean up large temporary DB files after reporting (keep JSON/CSV reports)
    for p in (base_db, db_only_copy, cached_copy, seed_json):
        for suffix in ("", "-wal", "-shm"):
            fp = Path(str(p) + suffix)
            if fp.exists():
                fp.unlink()
    # Keep unused asyncio import silent
    _ = asyncio


if __name__ == "__main__":
    main()
