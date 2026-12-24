"""High-concurrency multi-process keep-alive HTTP/1.1 load tester.

Avoids httpx/httpcore O(N) connection-pool bottlenecks so the load generator
can saturate FastAPI servers at 5,000–30,000+ RPS and 1,000–4,000+ concurrent
persistent connections across multiple CPU cores on localhost.

Supports:
  - redirect_zipf: Zipf-skewed hot-link redirects (realistic viral traffic)
  - redirect_uniform: Uniform distribution across all seeded links
  - redirect_404_probe: Repeated unknown codes (negative cache / penetration test)
  - mixed_workload: 80% redirect, 10% 404, 5% GET stats, 5% POST create
  - redirect_during_argon2_auth: Redirect latency under concurrent Argon2 logins/registers
  - click_accuracy: Exact 1,000 concurrent clicks verifying zero analytics loss
  - Prometheus /metrics & /api/ops/stats snapshot capture
"""

from __future__ import annotations

import argparse
import asyncio
import bisect
import json
import math
import multiprocessing as mp
import random
import statistics
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    weight = rank - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def build_zipf_cdf(n: int, alpha: float = 1.15) -> list[float]:
    weights = [1.0 / ((i + 1) ** alpha) for i in range(n)]
    total = sum(weights)
    cdf: list[float] = []
    acc = 0.0
    for w in weights:
        acc += w / total
        cdf.append(acc)
    cdf[-1] = 1.0
    return cdf


def pick_zipf(codes: list[str], cdf: list[float], rng: random.Random) -> str:
    idx = bisect.bisect_left(cdf, rng.random())
    return codes[idx] if idx < len(codes) else codes[-1]


@dataclass
class ScenarioResult:
    name: str
    concurrency: int
    duration_s: float
    total_requests: int
    ok_requests: int
    error_requests: int
    status_counts: dict[str, int]
    rps: float
    error_rate_pct: float
    latency_ms: dict[str, float]
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "concurrency": self.concurrency,
            "duration_s": round(self.duration_s, 3),
            "total_requests": self.total_requests,
            "ok_requests": self.ok_requests,
            "error_requests": self.error_requests,
            "status_counts": self.status_counts,
            "rps": round(self.rps, 1),
            "error_rate_pct": round(self.error_rate_pct, 3),
            "latency_ms": {k: round(v, 2) for k, v in self.latency_ms.items()},
            "extra": self.extra,
        }


async def _read_http_response(reader: asyncio.StreamReader, timeout_s: float) -> int:
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout_s)
    first_line_end = head.find(b"\r\n")
    first_line = head[:first_line_end] if first_line_end != -1 else head
    parts = first_line.split(b" ", 2)
    status_code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0

    content_length = 0
    for line in head.split(b"\r\n")[1:]:
        if line.lower().startswith(b"content-length:"):
            raw_len = line.split(b":", 1)[1].strip()
            if raw_len.isdigit():
                content_length = int(raw_len)
            break
    if content_length > 0:
        await asyncio.wait_for(reader.readexactly(content_length), timeout=timeout_s)
    return status_code


def _build_request_bytes(
    *,
    method: str,
    path: str,
    host_header: str,
    xff: str,
    auth: str | None = None,
    body: bytes | None = None,
    content_type: str | None = None,
) -> bytes:
    lines = [
        f"{method} {path} HTTP/1.1",
        f"Host: {host_header}",
        f"X-Forwarded-For: {xff}",
        "Connection: keep-alive",
    ]
    if auth:
        lines.append(f"Authorization: Bearer {auth}")
    if content_type:
        lines.append(f"Content-Type: {content_type}")
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


def _worker_process_main(cfg: dict[str, Any], out_queue: mp.Queue) -> None:
    result = asyncio.run(_run_shard(cfg))
    out_queue.put(result)


async def _run_shard(cfg: dict[str, Any]) -> dict[str, Any]:
    host: str = cfg["host"]
    port: int = cfg["port"]
    host_header = f"{host}:{port}"
    scenario: str = cfg["scenario"]
    concurrency: int = cfg["concurrency"]
    duration_s: float = cfg["duration_s"]
    warmup_s: float = cfg["warmup_s"]
    timeout_s: float = cfg["timeout_s"]
    codes: list[str] = cfg["codes"]
    tokens: list[str] = cfg["tokens"]
    missing_pool: list[str] = cfg["missing_pool"]
    expected: set[int] = set(cfg["expected_statuses"])
    shard_id: int = cfg["shard_id"]
    start_at: float = cfg["start_at"]

    cdf = build_zipf_cdf(len(codes), alpha=1.15)
    sample_cap = cfg["sample_cap"]
    latencies: list[float] = []
    statuses: Counter[str] = Counter()
    ok = 0
    errors = 0
    conn_errors = 0
    create_seq = shard_id * 1_000_000

    # Pre-encode hot GET requests when possible for minimal client CPU overhead
    zipf_reqs = [
        _build_request_bytes(
            method="GET",
            path=f"/{code}",
            host_header=host_header,
            xff="10.0.0.1",
        )
        for code in codes
    ]
    _ = zipf_reqs

    # Wait until coordinated start time minus connection ramp window
    ramp_s = min(4.0, max(0.3, concurrency / 300.0))
    now_wall = time.time()
    wait_connect = (start_at - ramp_s) - now_wall
    if wait_connect > 0:
        await asyncio.sleep(wait_connect)

    # Bound simultaneous TCP SYN handshakes so OS listen backlog isn't overrun during connect phase
    connect_sem = asyncio.Semaphore(16)
    measure_start = start_at + warmup_s
    measure_end = measure_start + duration_s

    async def vu(vid: int) -> None:
        nonlocal ok, errors, conn_errors, create_seq
        global_id = shard_id * 10_000 + vid
        rng = random.Random(global_id + 42)
        xff = f"10.{(global_id // 65025) % 250}.{(global_id // 250) % 250}.{(global_id % 250) + 1}"

        reader: asyncio.StreamReader | None = None
        writer: asyncio.StreamWriter | None = None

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
        except Exception as exc:
            conn_errors += 1
            errors += 1
            statuses[f"Init{type(exc).__name__}"] += 1
            return

        # Prebuild static requests per VU
        pre_codes = (
            [
                _build_request_bytes(method="GET", path=f"/{c}", host_header=host_header, xff=xff)
                for c in codes
            ]
            if scenario in ("redirect_zipf", "redirect_uniform", "mixed_workload")
            else []
        )
        pre_missing = (
            [
                _build_request_bytes(method="GET", path=f"/{c}", host_header=host_header, xff=xff)
                for c in missing_pool
            ]
            if scenario in ("redirect_404_probe", "mixed_workload")
            else []
        )

        # Wait until coordinated firing line
        wait_fire = start_at - time.time()
        if wait_fire > 0:
            await asyncio.sleep(wait_fire)

        req_idx = 0
        try:
            while True:
                t_wall = time.time()
                if t_wall >= measure_end:
                    break

                if scenario == "redirect_zipf":
                    idx = bisect.bisect_left(cdf, rng.random())
                    if idx >= len(pre_codes):
                        idx = len(pre_codes) - 1
                    payload = pre_codes[idx]
                elif scenario == "redirect_uniform":
                    payload = pre_codes[rng.randrange(len(pre_codes))]
                elif scenario == "redirect_404_probe":
                    payload = pre_missing[rng.randrange(len(pre_missing))]
                elif scenario == "mixed_workload":
                    roll = rng.random()
                    if roll < 0.80:
                        idx = bisect.bisect_left(cdf, rng.random())
                        payload = pre_codes[idx if idx < len(pre_codes) else len(pre_codes) - 1]
                    elif roll < 0.90:
                        payload = pre_missing[rng.randrange(len(pre_missing))]
                    elif roll < 0.95:
                        idx = rng.randrange(len(codes))
                        payload = _build_request_bytes(
                            method="GET",
                            path=f"/api/links/{codes[idx]}",
                            host_header=host_header,
                            xff=xff,
                            auth=tokens[idx % len(tokens)],
                        )
                    else:
                        create_seq += 1
                        body = json.dumps({"url": f"https://example.com/mixed/{create_seq}"}).encode("utf-8")
                        payload = _build_request_bytes(
                            method="POST",
                            path="/api/links",
                            host_header=host_header,
                            xff=xff,
                            auth=tokens[vid % len(tokens)],
                            body=body,
                            content_type="application/json",
                        )
                else:
                    raise ValueError(f"Unknown scenario: {scenario}")

                t0 = time.perf_counter()
                try:
                    writer.write(payload)
                    await writer.drain()
                    status_code = await _read_http_response(reader, timeout_s)
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    if t_wall >= measure_start:
                        statuses[str(status_code)] += 1
                        if status_code in expected:
                            ok += 1
                        else:
                            errors += 1
                        if len(latencies) < sample_cap:
                            latencies.append(elapsed_ms)
                        elif rng.random() < 0.1:
                            latencies[rng.randrange(sample_cap)] = elapsed_ms
                except Exception as exc:
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    if t_wall >= measure_start:
                        statuses[type(exc).__name__] += 1
                        errors += 1
                        if len(latencies) < sample_cap:
                            latencies.append(elapsed_ms)
                    # Reconnect cleanly if peer closed keep-alive socket
                    try:
                        writer.close()
                        await writer.wait_closed()
                    except Exception:
                        pass
                    try:
                        reader, writer = await connect()
                    except Exception:
                        conn_errors += 1
                        return
                req_idx += 1
        finally:
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass

    await asyncio.gather(*(vu(i) for i in range(concurrency)))
    return {
        "ok": ok,
        "errors": errors,
        "conn_errors": conn_errors,
        "statuses": dict(statuses),
        "latencies": latencies,
    }


def run_scenario_multiprocess(
    *,
    name: str,
    base_urls: list[str],
    concurrency: int,
    duration_s: float,
    warmup_s: float,
    timeout_s: float,
    codes: list[str],
    tokens: list[str],
    missing_pool: list[str],
    expected_statuses: set[int],
    gen_procs: int,
) -> ScenarioResult:
    n_procs = max(len(base_urls), min(gen_procs, concurrency))
    base_per_proc = concurrency // n_procs
    rem = concurrency % n_procs
    shards = [base_per_proc + (1 if i < rem else 0) for i in range(n_procs)]

    # Coordinate all generator processes to connect first and fire simultaneously
    max_shard_c = max(shards)
    ramp_lead_s = min(4.5, max(1.0, max_shard_c / 300.0)) + 0.6
    start_at = time.time() + ramp_lead_s
    sample_cap = max(5_000, 60_000 // n_procs)

    queue: mp.Queue = mp.Queue()
    procs: list[mp.Process] = []
    for shard_id, shard_c in enumerate(shards):
        parsed = urlparse(base_urls[shard_id % len(base_urls)])
        cfg = {
            "host": parsed.hostname or "127.0.0.1",
            "port": parsed.port or 80,
            "scenario": name,
            "concurrency": shard_c,
            "duration_s": duration_s,
            "warmup_s": warmup_s,
            "timeout_s": timeout_s,
            "codes": codes,
            "tokens": tokens,
            "missing_pool": missing_pool,
            "expected_statuses": list(expected_statuses),
            "shard_id": shard_id,
            "start_at": start_at,
            "sample_cap": sample_cap,
        }
        p = mp.Process(target=_worker_process_main, args=(cfg, queue))
        p.start()
        procs.append(p)

    ok = 0
    errors = 0
    conn_errors = 0
    statuses: Counter[str] = Counter()
    latencies: list[float] = []
    for _ in procs:
        part = queue.get()
        ok += part["ok"]
        errors += part["errors"]
        conn_errors += part["conn_errors"]
        statuses.update(part["statuses"])
        latencies.extend(part["latencies"])
    for p in procs:
        p.join()

    total = ok + errors
    latencies.sort()
    return ScenarioResult(
        name=name,
        concurrency=concurrency,
        duration_s=duration_s,
        total_requests=total,
        ok_requests=ok,
        error_requests=errors,
        status_counts=dict(statuses.most_common()),
        rps=total / max(0.001, duration_s),
        error_rate_pct=(errors / total * 100.0) if total else 0.0,
        latency_ms={
            "min": latencies[0] if latencies else 0.0,
            "mean": statistics.fmean(latencies) if latencies else 0.0,
            "p50": percentile(latencies, 50),
            "p90": percentile(latencies, 90),
            "p95": percentile(latencies, 95),
            "p99": percentile(latencies, 99),
            "max": latencies[-1] if latencies else 0.0,
        },
        extra={"gen_procs": n_procs, "conn_errors": conn_errors},
    )


async def seed_data(base_url: str, num_links: int, num_users: int) -> tuple[list[str], list[str]]:
    tokens: list[str] = []
    run_tag = int(time.time())
    limits = httpx.Limits(max_connections=64, max_keepalive_connections=32)
    async with httpx.AsyncClient(base_url=base_url, limits=limits, timeout=30.0) as client:
        for i in range(num_users):
            email = f"loaduser_{run_tag}_{i}@example.com"
            password = "LoadTestPassword123!"
            seed_ip = {"X-Forwarded-For": f"10.200.0.{(i % 250) + 1}"}
            resp = await client.post("/api/auth/register", json={"email": email, "password": password}, headers=seed_ip)
            if resp.status_code == 201:
                tokens.append(resp.json()["access_token"])
            elif resp.status_code == 409:
                login = await client.post(
                    "/api/auth/login",
                    data={"username": email, "password": password},
                    headers=seed_ip,
                )
                login.raise_for_status()
                tokens.append(login.json()["access_token"])
            else:
                raise RuntimeError(f"Failed to register {email}: {resp.status_code} {resp.text}")

        sem = asyncio.Semaphore(20)

        async def create_one(idx: int) -> str:
            async with sem:
                token = tokens[idx % len(tokens)]
                resp = await client.post(
                    "/api/links",
                    json={"url": f"https://example.com/benchmark/target/{run_tag}/{idx}"},
                    headers={
                        "Authorization": f"Bearer {token}",
                        "X-Forwarded-For": f"10.201.{(idx // 250) % 250}.{(idx % 250) + 1}",
                    },
                )
                resp.raise_for_status()
                return resp.json()["short_code"]

        codes = await asyncio.gather(*(create_one(i) for i in range(num_links)))

    return tokens, list(codes)


async def run_auth_storm(base_url: str, probe_code: str, duration_s: float, timeout_s: float) -> ScenarioResult:
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    host_header = f"{host}:{port}"

    latencies: list[float] = []
    statuses: Counter[str] = Counter()
    ok = 0
    errors = 0
    stop_at = time.perf_counter() + duration_s
    run_tag = int(time.time())

    async def redirect_worker(wid: int) -> None:
        nonlocal ok, errors
        req = _build_request_bytes(
            method="GET",
            path=f"/{probe_code}",
            host_header=host_header,
            xff=f"10.4.0.{(wid % 250) + 1}",
        )
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_s)
        except Exception as exc:
            errors += 1
            statuses[type(exc).__name__] += 1
            return
        try:
            while time.perf_counter() < stop_at:
                t0 = time.perf_counter()
                try:
                    writer.write(req)
                    await writer.drain()
                    code = await _read_http_response(reader, timeout_s)
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    statuses[str(code)] += 1
                    if code == 307:
                        ok += 1
                    else:
                        errors += 1
                except Exception as exc:
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    statuses[type(exc).__name__] += 1
                    errors += 1
                    break
        finally:
            writer.close()

    async def auth_worker(wid: int) -> None:
        async with httpx.AsyncClient(base_url=base_url, timeout=timeout_s) as client:
            while time.perf_counter() < stop_at:
                try:
                    ns = time.time_ns()
                    await client.post(
                        "/api/auth/register",
                        json={"email": f"storm_{run_tag}_{wid}_{ns}@example.com", "password": "StormPassword123!"},
                        headers={"X-Forwarded-For": f"10.6.{wid % 250}.{(ns % 250) + 1}"},
                    )
                except Exception:
                    pass

    r_tasks = [asyncio.create_task(redirect_worker(i)) for i in range(200)]
    a_tasks = [asyncio.create_task(auth_worker(i)) for i in range(8)]
    await asyncio.gather(*r_tasks, *a_tasks)

    total = ok + errors
    latencies.sort()
    return ScenarioResult(
        name="redirect_during_argon2_auth",
        concurrency=208,
        duration_s=duration_s,
        total_requests=total,
        ok_requests=ok,
        error_requests=errors,
        status_counts=dict(statuses.most_common()),
        rps=total / max(0.001, duration_s),
        error_rate_pct=(errors / total * 100.0) if total else 0.0,
        latency_ms={
            "min": latencies[0] if latencies else 0.0,
            "mean": statistics.fmean(latencies) if latencies else 0.0,
            "p50": percentile(latencies, 50),
            "p90": percentile(latencies, 90),
            "p95": percentile(latencies, 95),
            "p99": percentile(latencies, 99),
            "max": latencies[-1] if latencies else 0.0,
        },
    )


async def run_click_accuracy(base_url: str, token: str, count: int) -> dict[str, int]:
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    host_header = f"{host}:{port}"

    async with httpx.AsyncClient(base_url=base_url, timeout=20.0) as client:
        r_new = await client.post(
            "/api/links",
            json={"url": "https://example.com/click-accuracy-check"},
            headers={"Authorization": f"Bearer {token}", "X-Forwarded-For": "10.250.0.1"},
        )
        r_new.raise_for_status()
        acc_code = r_new.json()["short_code"]

    sem = asyncio.Semaphore(200)

    async def hit(i: int) -> int:
        async with sem:
            req = _build_request_bytes(
                method="GET",
                path=f"/{acc_code}",
                host_header=host_header,
                xff=f"10.9.{(i // 250) % 250}.{(i % 250) + 1}",
            )
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=10.0)
            try:
                writer.write(req)
                await writer.drain()
                return await _read_http_response(reader, 10.0)
            finally:
                writer.close()

    res = await asyncio.gather(*(hit(i) for i in range(count)), return_exceptions=True)
    ok_307 = sum(1 for item in res if item == 307)
    await asyncio.sleep(1.5)
    async with httpx.AsyncClient(base_url=base_url, timeout=20.0) as client:
        stats_after = await client.get(
            f"/api/links/{acc_code}",
            headers={"Authorization": f"Bearer {token}"},
        )
        recorded = stats_after.json()["clicks"] if stats_after.status_code == 200 else -1
    return {"sent": count, "redirect_307": ok_307, "recorded_clicks": recorded, "loss": ok_307 - recorded}


async def fetch_metrics_snapshot(base_url: str) -> dict[str, str]:
    interesting = (
        "cache_requests_total",
        "cache_singleflight_coalesced_total",
        "analytics_events_enqueued_total",
        "analytics_events_flushed_total",
        "analytics_events_dropped_total",
        "analytics_queue_depth",
        "rate_limit_decisions_total",
        "link_redirects_total",
        "http_request_duration_seconds",
    )
    out: dict[str, str] = {}
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
        r = await client.get("/metrics")
        if r.status_code != 200:
            return out
        for line in r.text.splitlines():
            if line.startswith("#") or not line:
                continue
            if line.startswith(interesting):
                key, _, val = line.rpartition(" ")
                out[key] = val
    return out


def print_result(res: ScenarioResult) -> None:
    lat = res.latency_ms
    print(
        f"[{res.name}] c={res.concurrency:<5} "
        f"rps={res.rps:>9.1f}  "
        f"ok={res.ok_requests:<7} err={res.error_requests:<5} ({res.error_rate_pct:>5.2f}%)  "
        f"p50={lat['p50']:>6.2f}ms  p95={lat['p95']:>6.2f}ms  p99={lat['p99']:>6.2f}ms  max={lat['max']:>7.2f}ms  "
        f"codes={res.status_counts}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument(
        "--urls",
        default="",
        help="Optional comma-separated backend URLs for multi-replica cluster test",
    )
    parser.add_argument("--concurrency", default="100,500,1000,2000")
    parser.add_argument("--duration", type=float, default=6.0)
    parser.add_argument("--warmup", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--seed-links", type=int, default=500)
    parser.add_argument("--seed-users", type=int, default=5)
    parser.add_argument("--gen-procs", type=int, default=4)
    parser.add_argument("--include-extra", action="store_true")
    parser.add_argument("--accuracy-count", type=int, default=1000)
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    target_urls = [u.strip() for u in args.urls.split(",") if u.strip()] if args.urls else [args.url]
    primary_url = target_urls[0]

    print(f"=== Load Test Targets: {target_urls} (gen_procs={args.gen_procs}) ===")
    t_seed = time.perf_counter()
    tokens, codes = asyncio.run(seed_data(primary_url, args.seed_links, args.seed_users))
    print(f"Seeded {args.seed_users} users, {args.seed_links} links in {time.perf_counter() - t_seed:.2f}s")

    concurrencies = [int(x.strip()) for x in args.concurrency.split(",") if x.strip()]
    missing_pool = [f"nope_{i:04d}" for i in range(100)]
    results: list[ScenarioResult] = []

    for c in concurrencies:
        res = run_scenario_multiprocess(
            name="redirect_zipf",
            base_urls=target_urls,
            concurrency=c,
            duration_s=args.duration,
            warmup_s=args.warmup,
            timeout_s=args.timeout,
            codes=codes,
            tokens=tokens,
            missing_pool=missing_pool,
            expected_statuses={307},
            gen_procs=args.gen_procs,
        )
        print_result(res)
        results.append(res)

    if args.include_extra:
        c_extra = concurrencies[-1]
        for scen_name, exp, c_val in (
            ("redirect_uniform", {307}, c_extra),
            ("redirect_404_probe", {404}, c_extra),
            ("mixed_workload", {200, 201, 307, 404}, min(c_extra, 1000)),
        ):
            res = run_scenario_multiprocess(
                name=scen_name,
                base_urls=target_urls,
                concurrency=c_val,
                duration_s=args.duration,
                warmup_s=args.warmup,
                timeout_s=args.timeout,
                codes=codes,
                tokens=tokens,
                missing_pool=missing_pool,
                expected_statuses=exp,
                gen_procs=args.gen_procs,
            )
            print_result(res)
            results.append(res)

        storm_res = asyncio.run(run_auth_storm(primary_url, codes[0], min(args.duration, 5.0), args.timeout))
        print_result(storm_res)
        results.append(storm_res)

    acc = asyncio.run(run_click_accuracy(primary_url, tokens[0], args.accuracy_count))
    print(
        f"[click_accuracy] sent={acc['sent']} 307s={acc['redirect_307']} "
        f"recorded_clicks={acc['recorded_clicks']} (loss={acc['loss']})"
    )

    metrics = asyncio.run(fetch_metrics_snapshot(primary_url))
    if metrics:
        print("=== Key Prometheus Metrics (Primary Node) ===")
        for k, v in sorted(metrics.items()):
            if "http_request_duration_seconds" not in k or "short_code" in k:
                print(f"  {k}: {v}")

    if args.output:
        payload = {
            "targets": target_urls,
            "gen_procs": args.gen_procs,
            "seed_links": args.seed_links,
            "seed_users": args.seed_users,
            "results": [r.to_dict() for r in results],
            "click_accuracy": acc,
            "metrics": metrics,
        }
        Path(args.output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Saved JSON report to {args.output}")


if __name__ == "__main__":
    mp.freeze_support()
    main()
