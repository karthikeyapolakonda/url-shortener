"""Independent performance audit runner (does NOT modify app source code).

Key audit-grade measurement guarantees:
  1. Validates BOTH HTTP status code AND exact `Location` header on 307 redirects.
  2. Separates TCP connect failures (`init_conn_errors`), in-flight HTTP errors
     (`http_errors`), and timeouts (`timeouts`) from successful requests (`ok_requests`).
  3. Computes `ok_rps = ok_requests / actual_elapsed_s` (actual wall-clock drain end
     minus measurement start — never inflates RPS with failed connect attempts!).
  4. Reports target VUs alongside `actually_connected_vus`.
  5. Samples BOTH server process tree CPU%/RSS AND load-generator CPU%/RSS via psutil.
  6. Verifies final SQLite `SUM(clicks)` and `COUNT(click_events)` after graceful drain.
"""

from __future__ import annotations

import argparse
import asyncio
import bisect
import csv
import json
import math
import multiprocessing as mp
import os
import random
import secrets
import shutil
import sqlite3
import statistics
import string
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psutil

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
AUDIT_DIR = Path(__file__).resolve().parent
RAW_DIR = AUDIT_DIR / "raw_logs"
CFG_DIR = AUDIT_DIR / "test_configurations"
CHARTS_DIR = AUDIT_DIR / "charts"
PY = str(BACKEND_DIR / ".venv" / "Scripts" / "python.exe")

TOTAL_URLS = 100_000
_ALPHABET = string.ascii_letters + string.digits


def pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (p / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] * (1.0 - (rank - lo)) + sorted_vals[hi] * (rank - lo)


def zipf_cdf(n: int, alpha: float = 1.15) -> list[float]:
    weights = [1.0 / ((i + 1) ** alpha) for i in range(n)]
    total = sum(weights)
    cdf: list[float] = []
    acc = 0.0
    for w in weights:
        acc += w / total
        cdf.append(acc)
    cdf[-1] = 1.0
    return cdf


def gen_codes(count: int, length: int = 7) -> list[str]:
    rng = secrets.SystemRandom()
    codes: set[str] = set()
    while len(codes) < count:
        for _ in range(count - len(codes)):
            codes.add("".join(rng.choice(_ALPHABET) for _ in range(length)))
    return list(codes)


def prepare_100k_db(db_path: Path) -> tuple[list[str], dict[str, str]]:
    """Create Alembic-migrated DB with 100,000 meaningful URL records and 5 users."""
    for s in ("", "-wal", "-shm"):
        fp = Path(str(db_path) + s)
        if fp.exists():
            fp.unlink()

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    subprocess.run(
        [PY, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    from pwdlib import PasswordHash

    pw_hash = PasswordHash.recommended().hash("AuditPassword123!")
    codes = gen_codes(TOTAL_URLS, 7)
    code_to_url: dict[str, str] = {}
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    conn.executemany(
        "INSERT INTO users (email, hashed_password, is_active) VALUES (?, ?, ?)",
        [(f"audit_u{i}@example.com", pw_hash, 1) for i in range(5)],
    )
    uids = [r[0] for r in conn.execute("SELECT id FROM users ORDER BY id").fetchall()]
    rows = []
    for i, c in enumerate(codes):
        url = f"https://example.com/articles/category-{i % 25}/item-{i}"
        code_to_url[c] = url
        # Descending initial clicks so codes[:1000] are the top-1000 prewarmed entries
        rows.append((uids[i % len(uids)], c, url, None, TOTAL_URLS - i, 1))
    conn.executemany(
        "INSERT INTO links (owner_id, short_code, original_url, expires_at, clicks, is_active) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.execute("PRAGMA synchronous=NORMAL")
    actual = conn.execute("SELECT COUNT(*) FROM links").fetchone()[0]
    conn.close()
    assert actual == TOTAL_URLS, f"Expected {TOTAL_URLS}, got {actual}"
    return codes, code_to_url


def start_uvicorn(
    *,
    db_path: Path,
    port: int,
    workers: int = 1,
    env_overrides: dict[str, str] | None = None,
    log_name: str,
) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "BASE_URL": f"http://127.0.0.1:{port}",
            "CACHE_ENABLED": "true",
            "L1_CACHE_ENABLED": "true",
            "L1_CACHE_TTL_SECONDS": "60",
            "CACHE_PREWARM_LIMIT": "1000",
            "CACHE_PUBSUB_ENABLED": "false",
            "FAST_REDIRECT_ENABLED": "true",
            "REDIS_ENABLED": "true",
            "REDIS_URL": "memory://",
            "RATE_LIMIT_ENABLED": "false",
            "TRUST_PROXY_HEADERS": "false",
            "METRICS_ENABLED": "true",
            "OPS_STATS_ENABLED": "true",
            "DB_QUERY_METRICS_ENABLED": "true",
            "ACCESS_LOG_ENABLED": "false",
            "LOG_LEVEL": "WARNING",
            "ANALYTICS_ENABLED": "true",
            "ANALYTICS_BATCH_SIZE": "500",
            "ANALYTICS_FLUSH_INTERVAL_MS": "250",
            "ANALYTICS_QUEUE_MAX_SIZE": "200000",
            "ANALYTICS_STORE_RAW_EVENTS": "true",
            "ANALYTICS_RAW_EVENT_SAMPLE_RATE": "1.0",
            "SQLITE_BUSY_TIMEOUT_MS": "15000",
            "EXPIRATION_WORKER_ENABLED": "true",
            "JWT_SECRET_KEY": "independent-audit-secret-key-not-production-123456",
        }
    )
    if env_overrides:
        env.update(env_overrides)

    out_fh = open(RAW_DIR / f"{log_name}_out.log", "w", encoding="utf-8")
    err_fh = open(RAW_DIR / f"{log_name}_err.log", "w", encoding="utf-8")
    cmd = [
        PY,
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
    ]
    if workers > 1:
        cmd += ["--workers", str(workers)]

    proc = subprocess.Popen(cmd, cwd=BACKEND_DIR, env=env, stdout=out_fh, stderr=err_fh, text=True)
    proc._audit_fhs = (out_fh, err_fh)  # type: ignore[attr-defined]
    for _ in range(80):
        time.sleep(0.25)
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health/ready", timeout=2.0)
            if r.status_code == 200:
                return proc
        except Exception:
            pass
    graceful_stop(proc, wait_s=3.0)
    raise RuntimeError(f"Server {log_name} on port {port} failed readiness check")


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def graceful_stop(proc: subprocess.Popen[str], wait_s: float = 10.0) -> None:
    """Stop server subprocess tree (NOTE: Windows terminate() is TerminateProcess)."""
    try:
        proc.terminate()
        proc.wait(timeout=wait_s)
    except Exception:
        kill_tree(proc.pid)
    finally:
        for fh in getattr(proc, "_audit_fhs", ()):
            try:
                fh.close()
            except Exception:
                pass


def _proc_tree_snapshot(pids: list[int]) -> list[psutil.Process]:
    seen: dict[int, psutil.Process] = {}
    for root_pid in pids:
        try:
            root = psutil.Process(root_pid)
            for child in root.children(recursive=True):
                seen[child.pid] = child
            if not root.children(recursive=True):
                seen[root.pid] = root
        except psutil.NoSuchProcess:
            pass
    return list(seen.values())


class TreeMonitor:
    """Samples aggregated CPU% (0..N*100 across N cores), normalized machine CPU%, and RSS MB."""

    def __init__(self, root_pids: list[int]) -> None:
        self.root_pids = root_pids
        self.cpu_samples: list[float] = []
        self.sys_cpu_samples: list[float] = []
        self.rss_samples: list[float] = []
        self._cores = max(1, os.cpu_count() or 1)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> dict[str, float]:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        avg_cpu = statistics.fmean(self.cpu_samples) if self.cpu_samples else 0.0
        return {
            "avg_cpu_pct": round(avg_cpu, 1),
            "avg_cpu_pct_norm_machine": round(avg_cpu / self._cores, 1),
            "peak_cpu_pct": round(max(self.cpu_samples), 1) if self.cpu_samples else 0.0,
            "avg_sys_cpu_pct": round(statistics.fmean(self.sys_cpu_samples), 1) if self.sys_cpu_samples else 0.0,
            "avg_rss_mb": round(statistics.fmean(self.rss_samples), 1) if self.rss_samples else 0.0,
            "peak_rss_mb": round(max(self.rss_samples), 1) if self.rss_samples else 0.0,
        }

    def _run(self) -> None:
        psutil.cpu_percent(interval=None)
        procs: dict[int, psutil.Process] = {p.pid: p for p in _proc_tree_snapshot(self.root_pids)}
        for p in procs.values():
            try:
                p.cpu_percent(interval=None)
            except Exception:
                pass
        while not self._stop.is_set():
            time.sleep(0.4)
            # Refresh map while preserving existing Process objects so cpu_percent deltas remain valid
            if not procs:
                for p in _proc_tree_snapshot(self.root_pids):
                    procs[p.pid] = p
                    try:
                        p.cpu_percent(interval=None)
                    except Exception:
                        pass
                continue
            total_cpu = 0.0
            total_rss = 0.0
            alive = 0
            dead: list[int] = []
            for pid, p in procs.items():
                try:
                    total_cpu += p.cpu_percent(interval=None)
                    total_rss += p.memory_info().rss / (1024 * 1024)
                    alive += 1
                except psutil.NoSuchProcess:
                    dead.append(pid)
            for pid in dead:
                procs.pop(pid, None)
            if alive:
                self.cpu_samples.append(total_cpu)
                self.sys_cpu_samples.append(psutil.cpu_percent(interval=None))
                self.rss_samples.append(total_rss)


async def _read_http_status_and_location(
    reader: asyncio.StreamReader,
    timeout_s: float,
) -> tuple[int, str | None]:
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout_s)
    lines = head.split(b"\r\n")
    parts = lines[0].split(b" ", 2)
    status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
    cl = 0
    location: str | None = None
    for line in lines[1:]:
        lower = line.lower()
        if lower.startswith(b"content-length:"):
            raw = line.split(b":", 1)[1].strip()
            if raw.isdigit():
                cl = int(raw)
        elif lower.startswith(b"location:"):
            location = line.split(b":", 1)[1].strip().decode("latin-1")
    if cl > 0:
        await asyncio.wait_for(reader.readexactly(cl), timeout=timeout_s)
    return status, location


def _build_req(method: str, path: str, host_hdr: str, xff: str, auth: str = "", body: bytes | None = None) -> bytes:
    lines = [
        f"{method} {path} HTTP/1.1",
        f"Host: {host_hdr}",
        f"X-Forwarded-For: {xff}",
        "Connection: keep-alive",
    ]
    if auth:
        lines.append(f"Authorization: Bearer {auth}")
    if body is not None:
        lines.append("Content-Type: application/json")
        lines.append(f"Content-Length: {len(body)}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


def _shard_entry(cfg: dict[str, Any], queue: mp.Queue) -> None:
    p = psutil.Process()
    p.cpu_percent(interval=None)
    result = asyncio.run(_run_audit_shard(cfg))
    result["gen_cpu_pct"] = p.cpu_percent(interval=None)
    result["gen_rss_mb"] = p.memory_info().rss / (1024 * 1024)
    queue.put(result)


async def _run_audit_shard(cfg: dict[str, Any]) -> dict[str, Any]:
    host: str = cfg["host"]
    port: int = cfg["port"]
    host_hdr = f"{host}:{port}"
    concurrency: int = cfg["concurrency"]
    mode: str = cfg["mode"]
    codes: list[str] = cfg["codes"]
    expected_urls: list[str] = cfg["expected_urls"]
    tokens: list[str] = cfg["tokens"]
    duration_s: float = cfg["duration_s"]
    warmup_s: float = cfg["warmup_s"]
    timeout_s: float = cfg["timeout_s"]
    start_at: float = cfg["start_at"]
    shard_id: int = cfg["shard_id"]

    cdf = zipf_cdf(len(codes), 1.15) if mode in ("hot_zipf", "cold_zipf", "mixed") else []
    measure_start = start_at + warmup_s
    measure_end = measure_start + duration_s

    connect_sem = asyncio.Semaphore(16)
    connected = 0
    init_errors = 0
    ok = 0
    http_errors = 0
    location_mismatches = 0
    timeouts = 0
    io_errors = 0
    statuses: Counter[str] = Counter()
    latencies: list[float] = []
    sample_cap = cfg["sample_cap"]
    actual_first_measure: float | None = None
    actual_last_measure: float | None = None
    create_seq = shard_id * 1_000_000

    async def vu(vid: int) -> None:
        nonlocal connected, init_errors, ok, http_errors, location_mismatches
        nonlocal timeouts, io_errors, actual_first_measure, actual_last_measure, create_seq

        gid = shard_id * 10_000 + vid
        rng = random.Random(gid + 1337)
        xff = f"10.{(gid // 62500) % 250}.{(gid // 250) % 250}.{(gid % 250) + 1}"

        async def connect() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            async with connect_sem:
                last_exc: Exception | None = None
                for attempt in range(3):
                    try:
                        return await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_s)
                    except OSError as exc:
                        last_exc = exc
                        await asyncio.sleep(0.05 * (attempt + 1))
                assert last_exc is not None
                raise last_exc

        try:
            reader, writer = await connect()
            connected += 1
        except Exception as exc:
            init_errors += 1
            statuses[f"Init{type(exc).__name__}"] += 1
            return

        # Pre-wait at coordinated firing line so all connected sockets fire together
        wait_s = start_at - time.time()
        if wait_s > 0:
            await asyncio.sleep(wait_s)

        try:
            while True:
                t_wall = time.time()
                if t_wall >= measure_end:
                    break

                exp_code_idx: int | None = None
                exp_statuses = {307}
                if mode in ("hot_zipf", "cold_zipf"):
                    idx = bisect.bisect_left(cdf, rng.random())
                    exp_code_idx = idx if idx < len(codes) else len(codes) - 1
                    payload = _build_req("GET", f"/{codes[exp_code_idx]}", host_hdr, xff)
                elif mode == "random_100k":
                    exp_code_idx = rng.randrange(len(codes))
                    payload = _build_req("GET", f"/{codes[exp_code_idx]}", host_hdr, xff)
                elif mode == "create_single":
                    create_seq += 1
                    body = json.dumps({"url": f"https://example.com/created/{shard_id}/{create_seq}"}).encode()
                    payload = _build_req("POST", "/api/links", host_hdr, xff, tokens[vid % len(tokens)], body)
                    exp_statuses = {201}
                elif mode == "create_bulk":
                    create_seq += 1
                    items = [
                        {"url": f"https://example.com/bulk/{shard_id}/{create_seq}/{j}"} for j in range(100)
                    ]
                    body = json.dumps({"items": items}).encode()
                    payload = _build_req("POST", "/api/links/bulk", host_hdr, xff, tokens[vid % len(tokens)], body)
                    exp_statuses = {201}
                elif mode == "mixed":
                    roll = rng.random()
                    if roll < 0.80:
                        idx = bisect.bisect_left(cdf, rng.random())
                        exp_code_idx = idx if idx < len(codes) else len(codes) - 1
                        payload = _build_req("GET", f"/{codes[exp_code_idx]}", host_hdr, xff)
                        exp_statuses = {307}
                    elif roll < 0.85:
                        payload = _build_req("GET", f"/nope_audit_{rng.randrange(200)}", host_hdr, xff)
                        exp_statuses = {404}
                    elif roll < 0.90:
                        idx = rng.randrange(len(codes))
                        payload = _build_req("GET", f"/api/links/{codes[idx]}", host_hdr, xff, tokens[idx % len(tokens)])
                        exp_statuses = {200}
                    elif roll < 0.95:
                        create_seq += 1
                        body = json.dumps({"url": f"https://example.com/mix/{shard_id}/{create_seq}"}).encode()
                        payload = _build_req("POST", "/api/links", host_hdr, xff, tokens[vid % len(tokens)], body)
                        exp_statuses = {201}
                    else:
                        payload = _build_req("GET", "/api/analytics/summary?top_limit=5", host_hdr, xff, tokens[vid % len(tokens)])
                        exp_statuses = {200}
                else:
                    raise ValueError(f"Unknown mode: {mode}")

                t0 = time.perf_counter()
                try:
                    writer.write(payload)
                    await writer.drain()
                    status, loc = await _read_http_status_and_location(reader, timeout_s)
                    t_done = time.time()
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    if t_wall >= measure_start:
                        if actual_first_measure is None or t_wall < actual_first_measure:
                            actual_first_measure = t_wall
                        if actual_last_measure is None or t_done > actual_last_measure:
                            actual_last_measure = t_done
                        statuses[str(status)] += 1
                        if status in exp_statuses:
                            if status == 307 and exp_code_idx is not None:
                                if loc == expected_urls[exp_code_idx]:
                                    ok += 1
                                else:
                                    location_mismatches += 1
                                    http_errors += 1
                            else:
                                ok += 1
                        else:
                            http_errors += 1
                        if len(latencies) < sample_cap:
                            latencies.append(elapsed_ms)
                        elif rng.random() < 0.1:
                            latencies[rng.randrange(sample_cap)] = elapsed_ms
                except TimeoutError:
                    if t_wall >= measure_start:
                        timeouts += 1
                        statuses["TimeoutError"] += 1
                        latencies.append((time.perf_counter() - t0) * 1000.0)
                    break
                except Exception as exc:
                    if t_wall >= measure_start:
                        io_errors += 1
                        statuses[type(exc).__name__] += 1
                        latencies.append((time.perf_counter() - t0) * 1000.0)
                    break
        finally:
            try:
                writer.close()
            except Exception:
                pass

    await asyncio.gather(*(vu(i) for i in range(concurrency)))
    return {
        "connected": connected,
        "init_errors": init_errors,
        "ok": ok,
        "http_errors": http_errors,
        "location_mismatches": location_mismatches,
        "timeouts": timeouts,
        "io_errors": io_errors,
        "statuses": dict(statuses),
        "latencies": latencies,
        "first_ts": actual_first_measure,
        "last_ts": actual_last_measure,
    }


def run_audit_stage(
    *,
    stage_label: str,
    mode: str,
    base_urls: list[str],
    server_pids: list[int],
    concurrency: int,
    codes: list[str],
    expected_urls: list[str],
    tokens: list[str],
    duration_s: float = 6.0,
    warmup_s: float = 1.5,
    timeout_s: float = 15.0,
    gen_procs: int = 4,
) -> dict[str, Any]:
    before_ops = [httpx.get(f"{u}/api/ops/stats", timeout=10.0).json() for u in base_urls]
    n_procs = max(len(base_urls), min(gen_procs, concurrency))
    base_c = concurrency // n_procs
    rem = concurrency % n_procs
    shards = [base_c + (1 if i < rem else 0) for i in range(n_procs)]

    lead_s = min(6.0, max(1.2, max(shards) / 200.0)) + 0.6
    start_at = time.time() + lead_s
    sample_cap = max(5_000, 60_000 // n_procs)

    mon = TreeMonitor(server_pids)
    mon.start()

    q: mp.Queue = mp.Queue()
    procs: list[mp.Process] = []
    for sid, sc in enumerate(shards):
        parsed = urlparse(base_urls[sid % len(base_urls)])
        cfg = {
            "host": parsed.hostname or "127.0.0.1",
            "port": parsed.port or 80,
            "concurrency": sc,
            "mode": mode,
            "codes": codes,
            "expected_urls": expected_urls,
            "tokens": tokens,
            "duration_s": duration_s,
            "warmup_s": warmup_s,
            "timeout_s": timeout_s,
            "start_at": start_at,
            "shard_id": sid,
            "sample_cap": sample_cap,
        }
        p = mp.Process(target=_shard_entry, args=(cfg, q))
        p.start()
        procs.append(p)

    parts = [q.get() for _ in procs]
    for p in procs:
        p.join()
    srv_hw = mon.stop()

    after_ops = [httpx.get(f"{u}/api/ops/stats", timeout=10.0).json() for u in base_urls]

    connected = sum(x["connected"] for x in parts)
    init_errors = sum(x["init_errors"] for x in parts)
    ok = sum(x["ok"] for x in parts)
    http_errors = sum(x["http_errors"] for x in parts)
    loc_mismatch = sum(x["location_mismatches"] for x in parts)
    timeouts = sum(x["timeouts"] for x in parts)
    io_errors = sum(x["io_errors"] for x in parts)
    statuses: Counter[str] = Counter()
    lats: list[float] = []
    for x in parts:
        statuses.update(x["statuses"])
        lats.extend(x["latencies"])

    first_vals = [x["first_ts"] for x in parts if x["first_ts"] is not None]
    last_vals = [x["last_ts"] for x in parts if x["last_ts"] is not None]
    actual_dur = (max(last_vals) - min(first_vals)) if (first_vals and last_vals) else duration_s
    actual_dur = max(0.001, actual_dur)

    lats.sort()
    http_attempts = ok + http_errors + timeouts + io_errors
    all_attempts = http_attempts + init_errors
    ok_rps = ok / actual_dur

    # Aggregate DB & cache deltas across all target nodes
    db_sel_d = sum(a["database_queries"]["SELECT"] - b["database_queries"]["SELECT"] for b, a in zip(before_ops, after_ops))
    db_ins_d = sum(a["database_queries"]["INSERT"] - b["database_queries"]["INSERT"] for b, a in zip(before_ops, after_ops))
    db_upd_d = sum(a["database_queries"]["UPDATE"] - b["database_queries"]["UPDATE"] for b, a in zip(before_ops, after_ops))
    l1_hits_d = sum(
        (a["cache"]["l1"]["hits"] + a["cache"]["l1"]["negative_hits"])
        - (b["cache"]["l1"]["hits"] + b["cache"]["l1"]["negative_hits"])
        for b, a in zip(before_ops, after_ops)
    )
    l1_miss_d = sum(a["cache"]["l1"]["misses"] - b["cache"]["l1"]["misses"] for b, a in zip(before_ops, after_ops))
    l2_hits_d = sum(
        (a["cache"]["l2"]["hits"] + a["cache"]["l2"]["negative_hits"])
        - (b["cache"]["l2"]["hits"] + b["cache"]["l2"]["negative_hits"])
        for b, a in zip(before_ops, after_ops)
    )
    sf_d = sum(a["cache"]["singleflight_coalesced"] - b["cache"]["singleflight_coalesced"] for b, a in zip(before_ops, after_ops))
    l1_total_d = l1_hits_d + l1_miss_d
    cache_hit_pct = ((l1_hits_d + l2_hits_d) / l1_total_d * 100.0) if l1_total_d else 0.0
    db_sel_reduction_pct = ((1.0 - (db_sel_d / l1_total_d)) * 100.0) if l1_total_d else 0.0

    gen_cpu_total = round(sum(x["gen_cpu_pct"] for x in parts), 1)
    gen_rss_total = round(sum(x["gen_rss_mb"] for x in parts), 1)

    rec = {
        "stage": stage_label,
        "mode": mode,
        "targets": base_urls,
        "target_vus": concurrency,
        "actually_connected_vus": connected,
        "init_conn_errors": init_errors,
        "actual_duration_s": round(actual_dur, 3),
        "ops_window_includes_warmup": warmup_s > 0,
        "ok_requests": ok,
        "http_errors": http_errors,
        "location_mismatches": loc_mismatch,
        "timeouts": timeouts,
        "io_errors": io_errors,
        "http_error_rate_pct": round(((http_errors + timeouts + io_errors) / http_attempts * 100.0) if http_attempts else 0.0, 3),
        "total_error_rate_pct": round(((http_errors + timeouts + io_errors + init_errors) / all_attempts * 100.0) if all_attempts else 0.0, 3),
        "ok_rps": round(ok_rps, 1),
        "avg_ms": round(statistics.fmean(lats), 2) if lats else 0.0,
        "p50_ms": round(pct(lats, 50), 2),
        "p90_ms": round(pct(lats, 90), 2),
        "p95_ms": round(pct(lats, 95), 2),
        "p99_ms": round(pct(lats, 99), 2),
        "max_ms": round(lats[-1], 2) if lats else 0.0,
        "status_counts": dict(statuses.most_common()),
        "cache_hit_pct": round(cache_hit_pct, 2),
        "db_select_reduction_pct": round(db_sel_reduction_pct, 2),
        "l1_total_delta": l1_total_d,
        "l1_hits_delta": l1_hits_d,
        "l2_hits_delta": l2_hits_d,
        "l1_misses_delta": l1_miss_d,
        "singleflight_coalesced_delta": sf_d,
        "db_selects_delta": db_sel_d,
        "db_inserts_delta": db_ins_d,
        "db_updates_delta": db_upd_d,
        "server_cpu_pct": srv_hw["avg_cpu_pct"],
        "server_cpu_pct_norm_machine": srv_hw["avg_cpu_pct_norm_machine"],
        "sys_cpu_pct": srv_hw["avg_sys_cpu_pct"],
        "server_peak_rss_mb": srv_hw["peak_rss_mb"],
        "gen_cpu_pct": gen_cpu_total,
        "gen_rss_mb": gen_rss_total,
        "end_queue_depth": sum(a["analytics"]["queue_depth"] for a in after_ops),
        "end_enqueued_delta": sum(a["analytics"]["enqueued_total"] - b["analytics"]["enqueued_total"] for b, a in zip(before_ops, after_ops)),
        "end_flushed_delta": sum(a["analytics"]["flushed_total"] - b["analytics"]["flushed_total"] for b, a in zip(before_ops, after_ops)),
        "end_dropped_total": sum(a["analytics"]["dropped_total"] for a in after_ops),
    }
    print(
        f"[{stage_label:<28}] vu={concurrency:<4} conn={connected:<4} initErr={init_errors:<4} "
        f"ok_rps={rec['ok_rps']:>8.1f} dur={rec['actual_duration_s']:>5.2f}s "
        f"p50={rec['p50_ms']:>6.1f} p95={rec['p95_ms']:>6.1f} p99={rec['p99_ms']:>6.1f} "
        f"httpErr={rec['http_error_rate_pct']:>5.2f}% locBad={loc_mismatch} "
        f"cache={rec['cache_hit_pct']:>6.2f}% sel={db_sel_d:<5} srvCPU={srv_hw['avg_cpu_pct']:>5.1f}% "
        f"sysCPU={srv_hw['avg_sys_cpu_pct']:>4.1f}% srvRSS={srv_hw['peak_rss_mb']:>5.1f}MB genCPU={gen_cpu_total:>5.1f}%"
    )
    return rec


def login_tokens(base_url: str, count: int = 5) -> list[str]:
    tokens = []
    with httpx.Client(base_url=base_url, timeout=15.0) as c:
        for i in range(count):
            r = c.post("/api/auth/login", data={"username": f"audit_u{i}@example.com", "password": "AuditPassword123!"})
            r.raise_for_status()
            tokens.append(r.json()["access_token"])
    return tokens


def run_cold_stampede(base_url: str, code: str, expected_url: str, concurrency: int = 200) -> dict[str, Any]:
    before = httpx.get(f"{base_url}/api/ops/stats", timeout=10.0).json()
    parsed = urlparse(base_url)
    host, port = parsed.hostname or "127.0.0.1", parsed.port or 80

    async def burst() -> tuple[int, int, int, int]:
        req = _build_req("GET", f"/{code}", f"{host}:{port}", "10.99.0.1")
        ready_count = 0
        fire = asyncio.Event()

        async def one() -> tuple[int, str | None]:
            nonlocal ready_count
            r, w = await asyncio.open_connection(host, port)
            ready_count += 1
            if ready_count == concurrency:
                fire.set()
            try:
                await asyncio.wait_for(fire.wait(), timeout=10.0)
                w.write(req)
                await w.drain()
                return await _read_http_status_and_location(r, 10.0)
            finally:
                w.close()

        results = await asyncio.gather(*(one() for _ in range(concurrency)), return_exceptions=True)
        ok = sum(1 for item in results if isinstance(item, tuple) and item[0] == 307 and item[1] == expected_url)
        bad_loc = sum(1 for item in results if isinstance(item, tuple) and item[0] == 307 and item[1] != expected_url)
        errs = len(results) - ok - bad_loc
        return ready_count, ok, bad_loc, errs

    connected, ok, bad_loc, errs = asyncio.run(burst())
    after = httpx.get(f"{base_url}/api/ops/stats", timeout=10.0).json()
    rec = {
        "code": code,
        "concurrency": concurrency,
        "connected_at_barrier": connected,
        "ok_307_valid_location": ok,
        "location_mismatches": bad_loc,
        "errors": errs,
        "db_selects_delta": after["database_queries"]["SELECT"] - before["database_queries"]["SELECT"],
        "singleflight_coalesced_delta": after["cache"]["singleflight_coalesced"] - before["cache"]["singleflight_coalesced"],
        "l1_misses_delta": after["cache"]["l1"]["misses"] - before["cache"]["l1"]["misses"],
    }
    print(f"[cold_stampede] c={concurrency} conn={connected} ok={ok} bad_loc={bad_loc} errs={errs} db_selects={rec['db_selects_delta']} coalesced={rec['singleflight_coalesced_delta']}")
    return rec


def run_ratelimit_check(base_url: str, code: str) -> dict[str, Any]:
    """Verify rate limiter actively enforces HTTP 429 on a single IP burst."""
    statuses: Counter[int] = Counter()
    with httpx.Client(base_url=base_url, timeout=10.0) as c:
        for _ in range(40):
            r = c.get(f"/{code}", headers={"X-Forwarded-For": "203.0.113.77"}, follow_redirects=False)
            statuses[r.status_code] += 1
    rec = {"limit_per_min": 30, "sent": 40, "status_counts": {str(k): v for k, v in statuses.items()}}
    print(f"[ratelimit_check] sent=40 statuses={rec['status_counts']}")
    return rec


def run_expiration_test(base_url: str, token: str, db_path: Path) -> dict[str, Any]:
    hdrs = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=base_url, timeout=15.0) as c:
        exp_codes = []
        act_codes = []
        for i in range(25):
            r1 = c.post("/api/links", json={"url": f"https://example.com/exp/{i}", "expires_in_days": 1}, headers=hdrs)
            r1.raise_for_status()
            exp_codes.append(r1.json()["short_code"])
            r2 = c.post("/api/links", json={"url": f"https://example.com/act/{i}"}, headers=hdrs)
            r2.raise_for_status()
            act_codes.append(r2.json()["short_code"])
        # Warm cache for both
        for code in exp_codes + act_codes:
            assert c.get(f"/{code}", follow_redirects=False).status_code == 307

        # Force expiration in SQLite directly (testing worker cleanup + expiry path)
        past_str = (datetime.now(UTC) - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        conn = sqlite3.connect(str(db_path))
        conn.executemany("UPDATE links SET expires_at = ? WHERE short_code = ?", [(past_str, code) for code in exp_codes])
        conn.commit()
        conn.close()

        # Restart/run worker test directly via cache/DB check using interval=1s server
        before_ops = c.get("/api/ops/stats").json()
        # Wait up to 3s for expiration worker (started with 1s interval in this phase)
        time.sleep(2.5)
        after_ops = c.get("/api/ops/stats").json()

        exp_statuses = Counter(c.get(f"/{code}", follow_redirects=False).status_code for code in exp_codes)
        act_statuses = Counter(c.get(f"/{code}", follow_redirects=False).status_code for code in act_codes)

    conn = sqlite3.connect(str(db_path))
    inactive_in_db = conn.execute(
        f"SELECT COUNT(*) FROM links WHERE is_active = 0 AND short_code IN ({','.join('?' * len(exp_codes))})",
        exp_codes,
    ).fetchone()[0]
    conn.close()
    rec = {
        "expired_count": len(exp_codes),
        "active_count": len(act_codes),
        "worker_cleaned_delta": after_ops["expiration_worker"]["cleaned_total"] - before_ops["expiration_worker"]["cleaned_total"],
        "db_marked_inactive": inactive_in_db,
        "expired_http_statuses": dict(exp_statuses),
        "active_http_statuses": dict(act_statuses),
    }
    print(f"[expiration_workload] cleaned={rec['worker_cleaned_delta']} db_inactive={inactive_in_db} exp_http={rec['expired_http_statuses']} act_http={rec['active_http_statuses']}")
    return rec


def _drain_analytics(base_url: str, max_wait_s: float = 25.0) -> tuple[dict[str, Any], float]:
    """Wait until analytics buffer reaches zero pending events before TerminateProcess on Windows."""
    t0 = time.perf_counter()
    deadline = t0 + max_wait_s
    last_ops: dict[str, Any] = {}
    stable_zero = 0
    while time.perf_counter() < deadline:
        last_ops = httpx.get(f"{base_url}/api/ops/stats", timeout=10.0).json()
        an = last_ops["analytics"]
        pending = an["enqueued_total"] - an["flushed_total"] - an["dropped_total"]
        if an["queue_depth"] == 0 and pending == 0:
            stable_zero += 1
            if stable_zero >= 2:
                return last_ops, round(time.perf_counter() - t0, 2)
        else:
            stable_zero = 0
        time.sleep(0.35)
    return last_ops, round(time.perf_counter() - t0, 2)


def run_sustained_soak(
    *,
    base_url: str,
    server_pid: int,
    db_path: Path,
    codes: list[str],
    expected_urls: list[str],
    duration_s: float = 180.0,
    concurrency: int = 200,
) -> dict[str, Any]:
    """Sustained load check sampling ops/CPU/RSS every 15s + drained SQLite count verification."""
    conn = sqlite3.connect(str(db_path))
    clicks_before = conn.execute("SELECT COALESCE(SUM(clicks), 0) FROM links").fetchone()[0]
    events_before = conn.execute("SELECT COUNT(*) FROM click_events").fetchone()[0]
    conn.close()

    ops_start = httpx.get(f"{base_url}/api/ops/stats", timeout=10.0).json()
    slices = []
    slice_len = 15.0
    n_slices = max(1, int(duration_s // slice_len))
    total_ok = 0
    total_errs = 0
    print(f"=== Sustained Soak Test: {n_slices} x {slice_len:.0f}s = {n_slices * slice_len:.0f}s @ c={concurrency} ===")
    for i in range(n_slices):
        rec = run_audit_stage(
            stage_label=f"soak_slice_{i + 1:02d}",
            mode="hot_zipf",
            base_urls=[base_url],
            server_pids=[server_pid],
            concurrency=concurrency,
            codes=codes[:1000],
            expected_urls=expected_urls[:1000],
            tokens=[""],
            duration_s=slice_len,
            warmup_s=0.0,
            gen_procs=4,
        )
        total_ok += rec["ok_requests"]
        total_errs += rec["http_errors"] + rec["timeouts"] + rec["io_errors"] + rec["init_conn_errors"]
        slices.append(rec)

    ops_pre_stop, drain_wait_s = _drain_analytics(base_url, max_wait_s=25.0)
    an0, an1 = ops_start["analytics"], ops_pre_stop["analytics"]
    return {
        "total_duration_s": n_slices * slice_len,
        "concurrency": concurrency,
        "total_ok_redirects": total_ok,
        "total_errors": total_errs,
        "drain_wait_s": drain_wait_s,
        "enqueued_delta": an1["enqueued_total"] - an0["enqueued_total"],
        "flushed_delta": an1["flushed_total"] - an0["flushed_total"],
        "dropped_delta": an1["dropped_total"] - an0["dropped_total"],
        "queue_depth_after_drain": an1["queue_depth"],
        "clicks_before_db": clicks_before,
        "events_before_db": events_before,
        "ops_pre_stop": ops_pre_stop,
        "slices": slices,
    }


def write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    if not rows:
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in rows:
            flat = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in r.items()}
            w.writerow(flat)


def _save_checkpoint(extra: dict[str, Any], results: list[dict[str, Any]]) -> None:
    (RAW_DIR / "audit_results.json").write_text(json.dumps({"meta": extra, "results": results}, indent=2), encoding="utf-8")
    write_csv(results, AUDIT_DIR / "benchmark_results.csv")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--soak-seconds", type=float, default=180.0)
    parser.add_argument("--skip-soak", action="store_true")
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)

    started_iso = datetime.now(UTC).isoformat()
    base_db = AUDIT_DIR / "_audit_100k_base.db"
    codes, code_to_url = prepare_100k_db(base_db)
    hot_codes = codes[:1000]
    hot_urls = [code_to_url[c] for c in hot_codes]
    all_urls = [code_to_url[c] for c in codes]
    cold_codes = codes[1000:11000]
    cold_urls = [code_to_url[c] for c in cold_codes]

    results: list[dict[str, Any]] = []
    extra: dict[str, Any] = {
        "started_at_utc": started_iso,
        "cpu_count_logical": os.cpu_count(),
        "total_ram_gb": round(psutil.virtual_memory().total / (1024**3), 2),
        "python_executable": PY,
        "db_mode": "sqlite+aiosqlite (WAL, synchronous=NORMAL)",
        "cache_mode": "L1 in-process dict + L2 InMemoryRedis (memory://)",
        "redis_real_server": False,
        "postgres_real_server": False,
        "phase_errors": [],
    }

    # --- 1. Single-worker staged sweep (3x trials each: 50, 100, 200, 500, 1000, 2000, 3000) ---
    try:
        db_s1 = AUDIT_DIR / "_audit_s1.db"
        shutil.copy2(base_db, db_s1)
        p = start_uvicorn(db_path=db_s1, port=8041, workers=1, log_name="single_staged")
        try:
            print("\n=== PHASE 1: Single-Worker 100K Staged Sweep (3x trials, Location-validated) ===")
            for c in (50, 100, 200, 500, 1000, 2000, 3000):
                for t in range(1, 4):
                    results.append(
                        run_audit_stage(
                            stage_label=f"s1_hot_c{c}_t{t}",
                            mode="hot_zipf",
                            base_urls=["http://127.0.0.1:8041"],
                            server_pids=[p.pid],
                            concurrency=c,
                            codes=hot_codes,
                            expected_urls=hot_urls,
                            tokens=[""],
                            duration_s=5.0,
                            warmup_s=1.0,
                            gen_procs=4,
                        )
                    )
        finally:
            graceful_stop(p)
    except Exception as exc:
        print(f"[PHASE 1 ERROR] {type(exc).__name__}: {exc}")
        extra["phase_errors"].append({"phase": "phase1_single_staged", "error": f"{type(exc).__name__}: {exc}"})
    _save_checkpoint(extra, results)

    # --- 2. Workloads B, C, D, E, F ---
    # 2B & 2C: Cold stampede + Cold Zipf 10K + Zipf 100K + True Random across ALL 100,000 URLs
    try:
        db_rand = AUDIT_DIR / "_audit_rand.db"
        shutil.copy2(base_db, db_rand)
        p = start_uvicorn(
            db_path=db_rand,
            port=8042,
            workers=1,
            env_overrides={"CACHE_PREWARM_LIMIT": "0"},
            log_name="workload_random_cold",
        )
        try:
            print("\n=== PHASE 2C: Cold-Cache Stampede & Cold Zipf (prewarm=0) ===")
            extra["cold_stampede"] = run_cold_stampede("http://127.0.0.1:8042", codes[50000], code_to_url[codes[50000]], 200)
            results.append(
                run_audit_stage(
                    stage_label="w_cold_zipf_10k_c200",
                    mode="cold_zipf",
                    base_urls=["http://127.0.0.1:8042"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=cold_codes,
                    expected_urls=cold_urls,
                    tokens=[""],
                    duration_s=6.0,
                    warmup_s=0.0,
                    gen_procs=4,
                )
            )
            print("\n=== PHASE 2B: True Random & Zipf Across ALL 100,000 Records ===")
            results.append(
                run_audit_stage(
                    stage_label="w_random_all_100k_c200",
                    mode="random_100k",
                    base_urls=["http://127.0.0.1:8042"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=codes,
                    expected_urls=all_urls,
                    tokens=[""],
                    duration_s=6.0,
                    warmup_s=1.0,
                    gen_procs=4,
                )
            )
            results.append(
                run_audit_stage(
                    stage_label="w_zipf_all_100k_c200",
                    mode="hot_zipf",
                    base_urls=["http://127.0.0.1:8042"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=codes,
                    expected_urls=all_urls,
                    tokens=[""],
                    duration_s=6.0,
                    warmup_s=1.0,
                    gen_procs=4,
                )
            )
        finally:
            graceful_stop(p)
    except Exception as exc:
        print(f"[PHASE 2B/2C ERROR] {type(exc).__name__}: {exc}")
        extra["phase_errors"].append({"phase": "phase2_random_cold", "error": f"{type(exc).__name__}: {exc}"})
    _save_checkpoint(extra, results)

    # 2D/E: URL creation + Mixed workload (with RATE_LIMIT_ENABLED=true & TRUST_PROXY_HEADERS=true)
    try:
        db_mix = AUDIT_DIR / "_audit_mix.db"
        shutil.copy2(base_db, db_mix)
        p = start_uvicorn(
            db_path=db_mix,
            port=8043,
            workers=1,
            env_overrides={
                "RATE_LIMIT_ENABLED": "true",
                "TRUST_PROXY_HEADERS": "true",
                "CREATE_LINK_RATE_LIMIT_PER_MINUTE": "5000",
                "REDIRECT_RATE_LIMIT_PER_MINUTE": "10000",
            },
            log_name="workload_create_mixed",
        )
        try:
            tokens = login_tokens("http://127.0.0.1:8043", 5)
            print("\n=== PHASE 2D & 2E: Creation & Mixed Workload (rate limiter ON) ===")
            results.append(
                run_audit_stage(
                    stage_label="w_create_single_c25",
                    mode="create_single",
                    base_urls=["http://127.0.0.1:8043"],
                    server_pids=[p.pid],
                    concurrency=25,
                    codes=hot_codes,
                    expected_urls=hot_urls,
                    tokens=tokens,
                    duration_s=5.0,
                    warmup_s=1.0,
                    gen_procs=2,
                )
            )
            results.append(
                run_audit_stage(
                    stage_label="w_create_bulk100_c10",
                    mode="create_bulk",
                    base_urls=["http://127.0.0.1:8043"],
                    server_pids=[p.pid],
                    concurrency=10,
                    codes=hot_codes,
                    expected_urls=hot_urls,
                    tokens=tokens,
                    duration_s=5.0,
                    warmup_s=1.0,
                    gen_procs=2,
                )
            )
            results.append(
                run_audit_stage(
                    stage_label="w_mixed_rl_on_c200",
                    mode="mixed",
                    base_urls=["http://127.0.0.1:8043"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=codes[:10000],
                    expected_urls=all_urls[:10000],
                    tokens=tokens,
                    duration_s=6.0,
                    warmup_s=1.0,
                    gen_procs=4,
                )
            )
        finally:
            graceful_stop(p)
    except Exception as exc:
        print(f"[PHASE 2D/2E ERROR] {type(exc).__name__}: {exc}")
        extra["phase_errors"].append({"phase": "phase2_create_mixed", "error": f"{type(exc).__name__}: {exc}"})
    _save_checkpoint(extra, results)

    # 2E-RL: Explicit 429 enforcement check
    try:
        db_rl = AUDIT_DIR / "_audit_rl.db"
        shutil.copy2(base_db, db_rl)
        p = start_uvicorn(
            db_path=db_rl,
            port=8049,
            workers=1,
            env_overrides={
                "RATE_LIMIT_ENABLED": "true",
                "TRUST_PROXY_HEADERS": "true",
                "REDIRECT_RATE_LIMIT_PER_MINUTE": "30",
            },
            log_name="workload_ratelimit_429",
        )
        try:
            extra["ratelimit_check"] = run_ratelimit_check("http://127.0.0.1:8049", hot_codes[0])
        finally:
            graceful_stop(p)
    except Exception as exc:
        print(f"[PHASE 2E-RL ERROR] {type(exc).__name__}: {exc}")
        extra["phase_errors"].append({"phase": "phase2_ratelimit_check", "error": f"{type(exc).__name__}: {exc}"})
    _save_checkpoint(extra, results)

    # 2F: Expiration worker workload (1s cleanup interval)
    try:
        db_exp = AUDIT_DIR / "_audit_exp.db"
        shutil.copy2(base_db, db_exp)
        p = start_uvicorn(
            db_path=db_exp,
            port=8044,
            workers=1,
            env_overrides={"EXPIRATION_CLEANUP_INTERVAL_SECONDS": "1.0", "EXPIRATION_BATCH_SIZE": "100"},
            log_name="workload_expiration",
        )
        try:
            tokens = login_tokens("http://127.0.0.1:8044", 1)
            print("\n=== PHASE 2F: Expiration Cleanup Worker Workload ===")
            extra["expiration"] = run_expiration_test("http://127.0.0.1:8044", tokens[0], db_exp)
        finally:
            graceful_stop(p)
    except Exception as exc:
        print(f"[PHASE 2F ERROR] {type(exc).__name__}: {exc}")
        extra["phase_errors"].append({"phase": "phase2_expiration", "error": f"{type(exc).__name__}: {exc}"})
    _save_checkpoint(extra, results)

    # --- 3. Multi-Worker & 4-Process Scaling (identical workload: c=400 & c=1000, 3x) ---
    print("\n=== PHASE 3: Scaling Comparison (1w, 2w, 4w Uvicorn + 4 independent procs) ===")
    for workers, port in ((1, 8045), (2, 8046), (4, 8047)):
        try:
            db_w = AUDIT_DIR / f"_audit_w{workers}.db"
            shutil.copy2(base_db, db_w)
            p = start_uvicorn(db_path=db_w, port=port, workers=workers, log_name=f"scale_{workers}w")
            try:
                for c in (400, 1000):
                    for t in range(1, 4):
                        results.append(
                            run_audit_stage(
                                stage_label=f"scale_{workers}w_c{c}_t{t}",
                                mode="hot_zipf",
                                base_urls=[f"http://127.0.0.1:{port}"],
                                server_pids=[p.pid],
                                concurrency=c,
                                codes=hot_codes,
                                expected_urls=hot_urls,
                                tokens=[""],
                                duration_s=5.0,
                                warmup_s=1.0,
                                gen_procs=4,
                            )
                        )
            finally:
                graceful_stop(p)
        except Exception as exc:
            print(f"[PHASE 3 {workers}w ERROR] {type(exc).__name__}: {exc}")
            extra["phase_errors"].append({"phase": f"phase3_{workers}w", "error": f"{type(exc).__name__}: {exc}"})
        _save_checkpoint(extra, results)

    # 4 independent ProactorEventLoop processes (no Windows 512 FD SelectorEventLoop limit)
    try:
        db_4p = AUDIT_DIR / "_audit_4p.db"
        shutil.copy2(base_db, db_4p)
        ports_4p = [8051, 8052, 8053, 8054]
        procs_4p = [start_uvicorn(db_path=db_4p, port=pt, workers=1, log_name=f"scale_4p_{pt}") for pt in ports_4p]
        try:
            urls_4p = [f"http://127.0.0.1:{pt}" for pt in ports_4p]
            pids_4p = [pr.pid for pr in procs_4p]
            for c in (400, 1000, 2000, 3000):
                for t in range(1, 4):
                    results.append(
                        run_audit_stage(
                            stage_label=f"scale_4p_c{c}_t{t}",
                            mode="hot_zipf",
                            base_urls=urls_4p,
                            server_pids=pids_4p,
                            concurrency=c,
                            codes=hot_codes,
                            expected_urls=hot_urls,
                            tokens=[""],
                            duration_s=5.0,
                            warmup_s=1.0,
                            gen_procs=4,
                        )
                    )
        finally:
            for pr in procs_4p:
                graceful_stop(pr)
    except Exception as exc:
        print(f"[PHASE 3 4p ERROR] {type(exc).__name__}: {exc}")
        extra["phase_errors"].append({"phase": "phase3_4p", "error": f"{type(exc).__name__}: {exc}"})
    _save_checkpoint(extra, results)

    # --- 4. Sustained-Load Soak + Final SQLite Click-Persistence Proof ---
    if not args.skip_soak:
        try:
            db_soak = AUDIT_DIR / "_audit_soak.db"
            shutil.copy2(base_db, db_soak)
            p = start_uvicorn(db_path=db_soak, port=8048, workers=1, log_name="soak_1w")
            try:
                soak_res = run_sustained_soak(
                    base_url="http://127.0.0.1:8048",
                    server_pid=p.pid,
                    db_path=db_soak,
                    codes=codes,
                    expected_urls=all_urls,
                    duration_s=args.soak_seconds,
                    concurrency=200,
                )
            finally:
                graceful_stop(p, wait_s=15.0)
                time.sleep(1.0)

            conn = sqlite3.connect(str(db_soak))
            clicks_after = conn.execute("SELECT COALESCE(SUM(clicks), 0) FROM links").fetchone()[0]
            events_after = conn.execute("SELECT COUNT(*) FROM click_events").fetchone()[0]
            conn.close()
            soak_res["clicks_after_db"] = clicks_after
            soak_res["events_after_db"] = events_after
            soak_res["db_click_delta"] = clicks_after - soak_res["clicks_before_db"]
            soak_res["db_event_delta"] = events_after - soak_res["events_before_db"]
            soak_res["persisted_vs_ok_diff"] = soak_res["db_click_delta"] - soak_res["total_ok_redirects"]
            soak_res["persisted_vs_enqueued_diff"] = soak_res["db_click_delta"] - soak_res["enqueued_delta"]
            extra["soak"] = soak_res
            print(
                f"[SOAK_DB_CHECK] ok_redirects={soak_res['total_ok_redirects']} "
                f"enq={soak_res['enqueued_delta']} flushed={soak_res['flushed_delta']} "
                f"dropped={soak_res['dropped_delta']} q_after={soak_res['queue_depth_after_drain']} "
                f"drain_s={soak_res['drain_wait_s']} "
                f"db_click_delta={soak_res['db_click_delta']} db_event_delta={soak_res['db_event_delta']} "
                f"diff_vs_ok={soak_res['persisted_vs_ok_diff']} diff_vs_enq={soak_res['persisted_vs_enqueued_diff']}"
            )
        except Exception as exc:
            print(f"[PHASE 4 SOAK ERROR] {type(exc).__name__}: {exc}")
            extra["phase_errors"].append({"phase": "phase4_soak", "error": f"{type(exc).__name__}: {exc}"})

    extra["finished_at_utc"] = datetime.now(UTC).isoformat()
    _save_checkpoint(extra, results)
    print(f"\nSAVED {RAW_DIR / 'audit_results.json'} and {AUDIT_DIR / 'benchmark_results.csv'}")

    # Clean up large temporary SQLite DB copies in benchmark_audit/
    for p_tmp in AUDIT_DIR.glob("_audit_*.db*"):
        try:
            p_tmp.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    mp.freeze_support()
    main()
