"""Re-run Phase 4 (create single/bulk + mixed) with max_links=200,000 so seeded 20K/user
accounts aren't quota-blocked by the new per-user link quota, plus a 3x s1 c=200 check."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
AUDIT_DIR = ROOT_DIR / "benchmark_audit"
REPORTS_DIR = ROOT_DIR / "benchmark_reports"
OPT_DIR = REPORTS_DIR / "optimized"
RAW_DIR = REPORTS_DIR / "raw_logs"

sys.path.insert(0, str(AUDIT_DIR))
import audit_runner as ar  # noqa: E402


def main() -> None:
    ar.RAW_DIR = RAW_DIR
    base_db = REPORTS_DIR / "_rerun_100k_base.db"
    codes, code_to_url = ar.prepare_100k_db(base_db)
    hot_codes = codes[:1000]
    hot_urls = [code_to_url[c] for c in hot_codes]
    all_urls = [code_to_url[c] for c in codes]

    # Set max_links=200,000 on seeded users (testing valid create/mixed throughput, not quota 429)
    import sqlite3

    conn = sqlite3.connect(str(base_db))
    conn.execute("UPDATE users SET max_links = 200000")
    conn.commit()
    conn.close()

    env = {
        "ANALYTICS_BACKEND": "memory",
        "ANALYTICS_DELIVERY_POLICY": "durable",
        "ANALYTICS_BATCH_SIZE": "1000",
        "ANALYTICS_ADAPTIVE_BATCH_MAX": "2000",
        "ANALYTICS_FLUSH_INTERVAL_MS": "150",
        "ANALYTICS_STORE_RAW_EVENTS": "true",
        "ANALYTICS_RAW_EVENT_SAMPLE_RATE": "1.0",
        "ANALYTICS_ROLLUP_ENABLED": "true",
        "ANALYTICS_IP_HASH_SALT": "bench-analytics-salt-123456",
        "L1_CACHE_MAX_SIZE": "10000",
        "CACHE_PREWARM_LIMIT": "1000",
        "DB_SLOW_QUERY_MS": "5000",
        "DEFAULT_USER_MAX_LINKS": "200000",
        "RATE_LIMIT_ENABLED": "true",
        "TRUST_PROXY_HEADERS": "true",
        "CREATE_LINK_RATE_LIMIT_PER_MINUTE": "5000",
        "REDIRECT_RATE_LIMIT_PER_MINUTE": "10000",
    }

    db = REPORTS_DIR / "_rerun_mix.db"
    shutil.copy2(base_db, db)
    p = ar.start_uvicorn(db_path=db, port=8076, workers=1, env_overrides=env, log_name="opt_rerun_p4")
    out: list[dict[str, Any]] = []
    try:
        tokens = ar.login_tokens("http://127.0.0.1:8076", 5)
        for t in range(1, 4):
            out.append(
                ar.run_audit_stage(
                    stage_label=f"opt_rerun_s1_hot_c200_t{t}",
                    mode="hot_zipf",
                    base_urls=["http://127.0.0.1:8076"],
                    server_pids=[p.pid],
                    concurrency=200,
                    codes=hot_codes,
                    expected_urls=hot_urls,
                    tokens=[""],
                    duration_s=5.0,
                    warmup_s=1.0,
                    gen_procs=4,
                )
            )
        out.append(
            ar.run_audit_stage(
                stage_label="opt_rerun_create_single_c25",
                mode="create_single",
                base_urls=["http://127.0.0.1:8076"],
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
        out.append(
            ar.run_audit_stage(
                stage_label="opt_rerun_create_bulk100_c10",
                mode="create_bulk",
                base_urls=["http://127.0.0.1:8076"],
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
        out.append(
            ar.run_audit_stage(
                stage_label="opt_rerun_mixed_rl_on_c200",
                mode="mixed",
                base_urls=["http://127.0.0.1:8076"],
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

    # Also test quick 100K-event durable batch drain with a 10s random-100K SQLite burst? No, keep clean & focused!
    (OPT_DIR / "rerun_phase4_results.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    for tmp in REPORTS_DIR.glob("_rerun_*.db*"):
        try:
            tmp.unlink()
        except Exception:
            pass
    print("SAVED", OPT_DIR / "rerun_phase4_results.json")


if __name__ == "__main__":
    import multiprocessing as mp

    mp.freeze_support()
    main()
