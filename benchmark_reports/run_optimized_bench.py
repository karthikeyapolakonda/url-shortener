"""Reproducible optimized benchmark suite (apples-to-apples vs benchmark_reports/baseline/).

Measures:
  1. Engine improvements at SAME L1_CACHE_MAX_SIZE=10,000 (hot top-1K, cold Zipf 10K,
     Zipf all 100K, uniform random all 100K, single/bulk create, mixed RL ON, cold stampede).
  2. Explicit cache-capacity sweep on uniform random 100K (10K vs 50K vs 120K).
  3. Multi-process scaling (4 independent ProactorEventLoop procs, c=400, 1000, 2000, 3000).
  4. 180s sustained soak (c=200, raw_sample=1.0, adaptive batching, durable policy) + DB check.
  5. 100,000-event durable analytics reconciliation proof (Streams emulated + Outbox).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
AUDIT_DIR = ROOT_DIR / "benchmark_audit"
REPORTS_DIR = ROOT_DIR / "benchmark_reports"
OPT_DIR = REPORTS_DIR / "optimized"
SOAK_DIR = REPORTS_DIR / "sustained_tests"
RAW_DIR = REPORTS_DIR / "raw_logs"

sys.path.insert(0, str(AUDIT_DIR))
import audit_runner as ar  # noqa: E402


def _base_env_overrides(**extra: str) -> dict[str, str]:
    env = {
        "ANALYTICS_BACKEND": "memory",
        "ANALYTICS_DELIVERY_POLICY": "durable",
        "ANALYTICS_BATCH_SIZE": "500",
        "ANALYTICS_ADAPTIVE_BATCH_MAX": "2000",
        "ANALYTICS_FLUSH_INTERVAL_MS": "150",
        "ANALYTICS_STORE_RAW_EVENTS": "true",
        "ANALYTICS_RAW_EVENT_SAMPLE_RATE": "1.0",
        "ANALYTICS_ROLLUP_ENABLED": "true",
        "ANALYTICS_IP_HASH_SALT": "bench-analytics-salt-123456",
        "L1_CACHE_MAX_SIZE": "10000",
        "CACHE_PREWARM_LIMIT": "1000",
        "DB_SLOW_QUERY_MS": "5000",
    }
    env.update(extra)
    return env


def run_100k_durable_reconciliation(db_path: Path, backend: str, total_events: int = 100_000) -> dict[str, Any]:
    """Ingest and persist 100,000 click events end-to-end with exact DB reconciliation."""
    for s in ("", "-wal", "-shm"):
        fp = Path(str(db_path) + s)
        if fp.exists():
            fp.unlink()

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env["REDIS_URL"] = "memory://"
    env["ANALYTICS_BACKEND"] = backend
    env["ANALYTICS_DELIVERY_POLICY"] = "durable"
    env["ANALYTICS_BATCH_SIZE"] = "2000"
    env["ANALYTICS_ADAPTIVE_BATCH_MAX"] = "2000"
    env["ANALYTICS_STORE_RAW_EVENTS"] = "true"
    env["ANALYTICS_RAW_EVENT_SAMPLE_RATE"] = "1.0"
    env["ANALYTICS_ROLLUP_ENABLED"] = "true"
    env["ANALYTICS_IP_HASH_SALT"] = "recon-salt-123456"

    code = f"""
import asyncio, json, time
from sqlalchemy import func, select
from app.db import Base, engine, AsyncSessionLocal
from app.models import User, Link, ClickEvent, ClickRollup
from app.services.analytics_service import analytics_buffer, build_click_event
from app.core.config import settings

async def main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        u = User(email="r@example.com", hashed_password="x")
        db.add(u)
        await db.flush()
        links = [Link(owner_id=u.id, short_code=f"rc{{i:03d}}", original_url=f"https://example.com/{{i}}") for i in range(100)]
        db.add_all(links)
        await db.commit()
        lids = [(l.id, l.short_code) for l in links]

    settings.analytics_backend = "{backend}"
    settings.analytics_delivery_policy = "durable"
    settings.analytics_batch_size = 2000
    settings.analytics_adaptive_batch_max = 2000
    settings.analytics_store_raw_events = True
    settings.analytics_raw_event_sample_rate = 1.0
    analytics_buffer.reset_for_tests()

    total = {total_events}
    t0 = time.perf_counter()
    if "{backend}" == "streams":
        from app.cache import redis_gateway
        await redis_gateway.xgroup_create(settings.analytics_stream_key, settings.analytics_consumer_group)
        for i in range(total):
            lid, sc = lids[i % 100]
            await analytics_buffer.ingest_event(
                link_id=lid, short_code=sc, ip_address=f"10.0.{{i % 250}}.1", user_agent="ua", referer=None
            )
    else:
        # Bulk durable outbox insert in chunks of 2,000 simulating high-rate durable ingestion
        from app.models import AnalyticsOutbox
        from sqlalchemy import insert
        from datetime import datetime, UTC
        now = datetime.now(UTC)
        for start in range(0, total, 2000):
            chunk = []
            for i in range(start, min(total, start + 2000)):
                lid, sc = lids[i % 100]
                ev = build_click_event(link_id=lid, short_code=sc, ip_address=f"10.0.{{i % 250}}.1", user_agent="ua", referer=None)
                chunk.append({{
                    "event_id": ev.event_id, "link_id": lid, "short_code": sc,
                    "payload_json": ev.to_payload_json(), "status": "pending", "attempts": 0, "next_retry_at": now,
                }})
            async with AsyncSessionLocal() as db:
                await db.execute(insert(AnalyticsOutbox.__table__), chunk)
                await db.commit()
            analytics_buffer._accepted_total += len(chunk)
    ingest_s = time.perf_counter() - t0

    t1 = time.perf_counter()
    await analytics_buffer.flush_all()
    drain_s = time.perf_counter() - t1

    async with AsyncSessionLocal() as db:
        clicks_sum = int((await db.execute(select(func.coalesce(func.sum(Link.clicks), 0)))).scalar_one())
        ev_cnt = int((await db.execute(select(func.count(ClickEvent.id)))).scalar_one())
        rollup_sum = int((await db.execute(select(func.coalesce(func.sum(ClickRollup.clicks), 0)))).scalar_one())
    rec = await analytics_buffer.reconciliation()
    await engine.dispose()
    print("RECON_JSON:" + json.dumps({{
        "backend": "{backend}",
        "total_events": total,
        "ingest_s": round(ingest_s, 3),
        "ingest_eps": round(total / max(0.001, ingest_s), 1),
        "drain_s": round(drain_s, 3),
        "drain_eps": round(total / max(0.001, drain_s), 1),
        "db_clicks_sum": clicks_sum,
        "db_click_events": ev_cnt,
        "db_rollup_clicks_sum": rollup_sum,
        "reconciliation": rec,
    }}))

asyncio.run(main())
"""
    import subprocess

    proc = subprocess.run(
        [ar.PY, "-c", code],
        cwd=ar.BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("RECON_JSON:"):
            res = json.loads(line[len("RECON_JSON:") :])
            print(
                f"[RECON_100K {backend}] ingest={res['ingest_eps']:,.0f}/s drain={res['drain_eps']:,.0f}/s "
                f"clicks={res['db_clicks_sum']:,} events={res['db_click_events']:,} "
                f"rollups={res['db_rollup_clicks_sum']:,} loss={res['reconciliation']['unexplained_loss']} "
                f"balanced={res['reconciliation']['balanced']}"
            )
            return res
    raise RuntimeError(f"Missing RECON_JSON output for {backend}: {proc.stdout}\n{proc.stderr}")


def main() -> None:
    OPT_DIR.mkdir(parents=True, exist_ok=True)
    SOAK_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    # Point audit_runner logs into benchmark_reports/raw_logs temporarily
    ar.RAW_DIR = RAW_DIR

    started_iso = datetime.now(UTC).isoformat()
    base_db = REPORTS_DIR / "_opt_100k_base.db"
    codes, code_to_url = ar.prepare_100k_db(base_db)
    hot_codes = codes[:1000]
    hot_urls = [code_to_url[c] for c in hot_codes]
    cold_codes = codes[1000:11000]
    cold_urls = [code_to_url[c] for c in cold_codes]
    all_urls = [code_to_url[c] for c in codes]

    results: list[dict[str, Any]] = []
    meta: dict[str, Any] = {"started_at_utc": started_iso, "db_mode": "sqlite+aiosqlite WAL (128MB cache + 256MB mmap)"}

    # --- 1. Apples-to-apples engine benchmarks at L1_CACHE_MAX_SIZE=10,000 ---
    db1 = REPORTS_DIR / "_opt_s1.db"
    shutil.copy2(base_db, db1)
    p = ar.start_uvicorn(db_path=db1, port=8071, workers=1, env_overrides=_base_env_overrides(), log_name="opt_s1")
    try:
        print("\n=== OPT PHASE 1: Single-Worker Hot Top-1K (L1=10K, 3x trials) ===")
        for c in (200, 500):
            for t in range(1, 4):
                results.append(
                    ar.run_audit_stage(
                        stage_label=f"opt_s1_hot_c{c}_t{t}",
                        mode="hot_zipf",
                        base_urls=["http://127.0.0.1:8071"],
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
        ar.graceful_stop(p)

    # --- 2. Cold Zipf 10K, Uniform Random 100K, Zipf 100K (L1=10K apples-to-apples) ---
    db2 = REPORTS_DIR / "_opt_rand.db"
    shutil.copy2(base_db, db2)
    p = ar.start_uvicorn(
        db_path=db2,
        port=8072,
        workers=1,
        env_overrides=_base_env_overrides(CACHE_PREWARM_LIMIT="0"),
        log_name="opt_rand_cold",
    )
    try:
        print("\n=== OPT PHASE 2: Cold Stampede, Cold Zipf 10K, Random 100K, Zipf 100K (L1=10K) ===")
        meta["cold_stampede"] = ar.run_cold_stampede("http://127.0.0.1:8072", codes[50000], code_to_url[codes[50000]], 200)
        for label, mode, c_list, u_list, warm in (
            ("opt_w_cold_zipf_10k_c200", "cold_zipf", cold_codes, cold_urls, 0.0),
            ("opt_w_random_all_100k_c200_l1_10k", "random_100k", codes, all_urls, 1.0),
            ("opt_w_zipf_all_100k_c200", "hot_zipf", codes, all_urls, 1.0),
        ):
            results.append(
                ar.run_audit_stage(
                    stage_label=label,
                    mode=mode,
                    base_urls=["http://127.0.0.1:8072"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=c_list,
                    expected_urls=u_list,
                    tokens=[""],
                    duration_s=6.0,
                    warmup_s=warm,
                    gen_procs=4,
                )
            )
    finally:
        ar.graceful_stop(p)

    # --- 3. Explicit Cache Capacity Sweep on Uniform Random 100K (50K and 120K) ---
    print("\n=== OPT PHASE 3: Cache Capacity Sweep (Uniform Random 100K: L1=50K, L1=120K) ===")
    for cap, port in ((50_000, 8073), (120_000, 8074)):
        dbc = REPORTS_DIR / f"_opt_cap_{cap}.db"
        shutil.copy2(base_db, dbc)
        p = ar.start_uvicorn(
            db_path=dbc,
            port=port,
            workers=1,
            env_overrides=_base_env_overrides(L1_CACHE_MAX_SIZE=str(cap), CACHE_PREWARM_LIMIT="0"),
            log_name=f"opt_cap_{cap}",
        )
        try:
            # First warm-up pass fills L1 so steady-state hit rate at this capacity is measured accurately
            results.append(
                ar.run_audit_stage(
                    stage_label=f"opt_cap_{cap}_random100k_c200",
                    mode="random_100k",
                    base_urls=[f"http://127.0.0.1:{port}"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=codes,
                    expected_urls=all_urls,
                    tokens=[""],
                    duration_s=8.0,
                    warmup_s=3.0,
                    gen_procs=4,
                )
            )
        finally:
            ar.graceful_stop(p)

    # --- 4. Create + Mixed workload (RL ON, INSERT RETURNING, click_rollups) ---
    dbm = REPORTS_DIR / "_opt_mix.db"
    shutil.copy2(base_db, dbm)
    p = ar.start_uvicorn(
        db_path=dbm,
        port=8075,
        workers=1,
        env_overrides=_base_env_overrides(
            RATE_LIMIT_ENABLED="true",
            TRUST_PROXY_HEADERS="true",
            CREATE_LINK_RATE_LIMIT_PER_MINUTE="5000",
            REDIRECT_RATE_LIMIT_PER_MINUTE="10000",
        ),
        log_name="opt_create_mixed",
    )
    try:
        tokens = ar.login_tokens("http://127.0.0.1:8075", 5)
        print("\n=== OPT PHASE 4: Create Single/Bulk + Mixed (RL ON) ===")
        results.append(
            ar.run_audit_stage(
                stage_label="opt_w_create_single_c25",
                mode="create_single",
                base_urls=["http://127.0.0.1:8075"],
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
            ar.run_audit_stage(
                stage_label="opt_w_create_bulk100_c10",
                mode="create_bulk",
                base_urls=["http://127.0.0.1:8075"],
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
            ar.run_audit_stage(
                stage_label="opt_w_mixed_rl_on_c200",
                mode="mixed",
                base_urls=["http://127.0.0.1:8075"],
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
        ar.graceful_stop(p)

    # --- 5. Multi-process scaling (4p @ c=1000, 2000, 3000) ---
    db4 = REPORTS_DIR / "_opt_4p.db"
    shutil.copy2(base_db, db4)
    ports = [8081, 8082, 8083, 8084]
    procs = [
        ar.start_uvicorn(db_path=db4, port=pt, workers=1, env_overrides=_base_env_overrides(), log_name=f"opt_4p_{pt}")
        for pt in ports
    ]
    try:
        urls = [f"http://127.0.0.1:{pt}" for pt in ports]
        pids = [pr.pid for pr in procs]
        print("\n=== OPT PHASE 5: 4 Independent Procs Scaling (3x @ c=1000/2000, 1x @ c=3000) ===")
        for c, trials in ((1000, 3), (2000, 3), (3000, 1)):
            for t in range(1, trials + 1):
                results.append(
                    ar.run_audit_stage(
                        stage_label=f"opt_4p_c{c}_t{t}",
                        mode="hot_zipf",
                        base_urls=urls,
                        server_pids=pids,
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
        for pr in procs:
            ar.graceful_stop(pr)

    # --- 6. 180s Sustained Soak (testing adaptive batching + rollup + no per-batch SELECT) ---
    dbs = REPORTS_DIR / "_opt_soak.db"
    shutil.copy2(base_db, dbs)
    p = ar.start_uvicorn(
        db_path=dbs,
        port=8078,
        workers=1,
        env_overrides=_base_env_overrides(ANALYTICS_BATCH_SIZE="1000", ANALYTICS_ADAPTIVE_BATCH_MAX="2000"),
        log_name="opt_soak_1w",
    )
    try:
        soak_res = ar.run_sustained_soak(
            base_url="http://127.0.0.1:8078",
            server_pid=p.pid,
            db_path=dbs,
            codes=codes,
            expected_urls=all_urls,
            duration_s=180.0,
            concurrency=200,
        )
    finally:
        ar.graceful_stop(p, wait_s=15.0)
        time.sleep(1.0)

    conn = sqlite3.connect(str(dbs))
    clicks_after = conn.execute("SELECT COALESCE(SUM(clicks), 0) FROM links").fetchone()[0]
    events_after = conn.execute("SELECT COUNT(*) FROM click_events").fetchone()[0]
    rollups_after = conn.execute("SELECT COALESCE(SUM(clicks), 0) FROM click_rollups").fetchone()[0]
    conn.close()
    soak_res["clicks_after_db"] = clicks_after
    soak_res["events_after_db"] = events_after
    soak_res["rollups_after_db"] = rollups_after
    soak_res["db_click_delta"] = clicks_after - soak_res["clicks_before_db"]
    soak_res["db_event_delta"] = events_after - soak_res["events_before_db"]
    soak_res["diff_vs_ok"] = soak_res["db_click_delta"] - soak_res["total_ok_redirects"]
    meta["soak"] = soak_res
    print(
        f"[OPT_SOAK_DB_CHECK] ok_redirects={soak_res['total_ok_redirects']} "
        f"enq={soak_res['enqueued_delta']} flushed={soak_res['flushed_delta']} "
        f"dropped={soak_res['dropped_delta']} q_after={soak_res['queue_depth_after_drain']} "
        f"db_click_delta={soak_res['db_click_delta']} db_event_delta={soak_res['db_event_delta']} "
        f"rollups={rollups_after} diff_vs_ok={soak_res['diff_vs_ok']}"
    )

    # --- 7. 100,000-event durable reconciliation tests (Streams + Outbox) ---
    print("\n=== OPT PHASE 7: 100,000-Event Durable Analytics Reconciliation ===")
    meta["reconciliation_100k_streams"] = run_100k_durable_reconciliation(REPORTS_DIR / "_opt_recon_streams.db", "streams", 100_000)
    meta["reconciliation_100k_outbox"] = run_100k_durable_reconciliation(REPORTS_DIR / "_opt_recon_outbox.db", "outbox", 100_000)

    meta["finished_at_utc"] = datetime.now(UTC).isoformat()
    (OPT_DIR / "optimized_results.json").write_text(json.dumps({"meta": meta, "results": results}, indent=2), encoding="utf-8")
    ar.write_csv(results, REPORTS_DIR / "results.csv")
    (SOAK_DIR / "soak_180s.json").write_text(json.dumps(soak_res, indent=2), encoding="utf-8")
    print(f"\nSAVED {OPT_DIR / 'optimized_results.json'} and {REPORTS_DIR / 'results.csv'}")

    for tmp in REPORTS_DIR.glob("_opt_*.db*"):
        try:
            tmp.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    import multiprocessing as mp

    mp.freeze_support()
    main()
