"""Targeted follow-up: (1) accurate server CPU% via persistent Process handles for 1w & 4p,
(2) independent Locust 2.48.0 headless verification on 100K DB at c=200 Zipf.
Does NOT modify backend/app/ or existing audit_results.json."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_runner as ar  # noqa: E402

ROOT = ar.ROOT_DIR
AUDIT_DIR = ar.AUDIT_DIR
RAW_DIR = ar.RAW_DIR
LOCUST_DIR = AUDIT_DIR / "locust_reports"
PY = ar.PY


def main() -> None:
    db_base = AUDIT_DIR / "_tmp_cpu_base.db"
    codes, code_to_url = ar.prepare_100k_db(db_base)
    hot_codes = codes[:1000]
    hot_urls = [code_to_url[c] for c in hot_codes]
    out: dict[str, object] = {}

    # 1. Single-worker CPU spot check (c=500)
    db1 = AUDIT_DIR / "_tmp_cpu_1w.db"
    shutil.copy2(db_base, db1)
    p = ar.start_uvicorn(db_path=db1, port=8061, workers=1, log_name="cpu_check_1w")
    try:
        out["single_c500"] = ar.run_audit_stage(
            stage_label="cpu_check_1w_c500",
            mode="hot_zipf",
            base_urls=["http://127.0.0.1:8061"],
            server_pids=[p.pid],
            concurrency=500,
            codes=hot_codes,
            expected_urls=hot_urls,
            tokens=[""],
            duration_s=5.0,
            warmup_s=1.0,
            gen_procs=4,
        )
        # 2. Locust 2.48.0 independent verification on 5,000-code sample (same sample size as benchmark_100k_report.json)
        seed_json = AUDIT_DIR / "_tmp_locust_seed.json"
        seed_json.write_text(json.dumps({"codes": codes[:5000], "tokens": []}), encoding="utf-8")
        env = os.environ.copy()
        env["SHORT_CODES_FILE"] = str(seed_json)
        env["LOCUST_MODE"] = "redirect_zipf"
        csv_prefix = LOCUST_DIR / "audit_locust_cached_zipf_200"
        mon = ar.TreeMonitor([p.pid])
        mon.start()
        subprocess.run(
            [
                PY,
                "-m",
                "locust",
                "-f",
                str(ROOT / "backend" / "tests" / "performance" / "locustfile.py"),
                "--headless",
                "-u",
                "200",
                "-r",
                "50",
                "-t",
                "12s",
                "--host",
                "http://127.0.0.1:8061",
                "--csv",
                str(csv_prefix),
                "--only-summary",
            ],
            cwd=ar.BACKEND_DIR,
            env=env,
            check=True,
        )
        out["locust_cached_zipf_200_hw"] = mon.stop()
    finally:
        ar.graceful_stop(p)

    # 3. 4 independent procs CPU spot check (c=2000 & c=3000)
    db4 = AUDIT_DIR / "_tmp_cpu_4p.db"
    shutil.copy2(db_base, db4)
    ports = [8062, 8063, 8064, 8065]
    procs = [ar.start_uvicorn(db_path=db4, port=pt, workers=1, log_name=f"cpu_check_4p_{pt}") for pt in ports]
    try:
        urls = [f"http://127.0.0.1:{pt}" for pt in ports]
        pids = [pr.pid for pr in procs]
        out["four_proc_c2000"] = ar.run_audit_stage(
            stage_label="cpu_check_4p_c2000",
            mode="hot_zipf",
            base_urls=urls,
            server_pids=pids,
            concurrency=2000,
            codes=hot_codes,
            expected_urls=hot_urls,
            tokens=[""],
            duration_s=5.0,
            warmup_s=1.0,
            gen_procs=4,
        )
        time.sleep(2.0)
        out["four_proc_c3000"] = ar.run_audit_stage(
            stage_label="cpu_check_4p_c3000",
            mode="hot_zipf",
            base_urls=urls,
            server_pids=pids,
            concurrency=3000,
            codes=hot_codes,
            expected_urls=hot_urls,
            tokens=[""],
            duration_s=5.0,
            warmup_s=1.0,
            gen_procs=4,
        )
    finally:
        for pr in procs:
            ar.graceful_stop(pr)

    (RAW_DIR / "followup_cpu_and_locust.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    for tmp in AUDIT_DIR.glob("_tmp_*"):
        try:
            tmp.unlink()
        except Exception:
            pass
    print("SAVED", RAW_DIR / "followup_cpu_and_locust.json")


if __name__ == "__main__":
    import multiprocessing as mp

    mp.freeze_support()
    main()
