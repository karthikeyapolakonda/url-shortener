# Independent Performance Audit Package (`benchmark_audit/`)

Complete reproducible evidence, raw logs, CSV tables, SVG charts, methodology critique, and final verdicts for the **Stub URL Shortener** (`backend/`). Core application code (`backend/app/`) and original historical reports (`backend/benchmarks/`) were **not modified or deleted**.

## Contents

| File / Directory | Description |
|---|---|
| [audit_summary.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/audit_summary.md) | Full credibility assessment, 3× Suite A results, soak DB check, and all 8 resume-statement evaluations |
| [methodology.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/methodology.md) | Concurrency definitions, 7 flaws found in old `load_test.py`/reports, and `audit_runner.py` instrumentation notes |
| [infrastructure.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/infrastructure.md) | Verified hardware/software specs, Mermaid architecture diagram (tested Suite A vs configured Suite B), pool audit |
| [historical_claims.csv](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/historical_claims.csv) | Line-by-line verdicts (`VERIFIED` / `PARTIALLY VERIFIED` / `NOT VERIFIED` / `CONTRADICTED`) for Claims A–D |
| [benchmark_results.csv](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/benchmark_results.csv) | Every individual trial executed by `audit_runner.py` (56 rows) |
| [reproducibility_commands.md](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/reproducibility_commands.md) | Exact Suite A commands + Suite B Docker/PostgreSQL/Redis runbook |
| [audit_runner.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/audit_runner.py) | Independent `Location`-validated benchmark runner |
| [verify_cpu_and_locust.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/verify_cpu_and_locust.py) | Follow-up server-CPU check & independent Locust 2.48.0 run |
| [generate_charts.py](file:///C:/Users/karth/.gemini/antigravity/scratch/url-shortener-main/benchmark_audit/generate_charts.py) | Pure-Python SVG chart generator |
| `raw_logs/` | `audit_results.json`, `followup_cpu_and_locust.json`, server stdout/stderr logs, and `historical/` (30 archived files) |
| `locust_reports/` | 44 archived historical Locust CSVs + `audit_locust_cached_zipf_200_*.csv` |
| `test_configurations/` | `run_environment.json` (exact OS, CPU, RAM, packages, missing daemons, Suite A settings) |
| `charts/` | 4 SVG charts (`single_worker_rps_latency.svg`, `workload_comparison.svg`, `worker_scaling.svg`, `soak_timeline.svg`) |
