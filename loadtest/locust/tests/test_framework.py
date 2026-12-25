"""Offline unit tests verifying fail-closed guards, thresholds, redaction, reports, and cleanup."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loadtest.locust.config import (
    LoadTestConfig,
    ThresholdConfig,
    load_config_from_env,
    parse_duration_seconds,
)
from loadtest.locust.environment_guard import SafetyGuardError, validate_environment
from loadtest.locust.listeners.reporting import (
    build_summary_payload,
    make_run_report_dir,
    redact_secrets,
    write_reports,
)
from loadtest.locust.listeners.thresholds import (
    RunTelemetry,
    check_auto_stop,
    evaluate_verdict,
)
from loadtest.locust.test_data.fixtures import TestFixtures, build_zipf_cdf, load_fixtures


def test_parse_duration_seconds_variants():
    assert parse_duration_seconds("60") == 60
    assert parse_duration_seconds("60s") == 60
    assert parse_duration_seconds("3m") == 180
    assert parse_duration_seconds("30m") == 1800
    assert parse_duration_seconds("1h30m") == 5400
    with pytest.raises(ValueError):
        parse_duration_seconds("bogus")


def test_env_config_validation_and_safe_defaults(monkeypatch: pytest.MonkeyPatch):
    for key in (
        "LOADTEST_ENV",
        "LOCUST_HOST",
        "ALLOW_PRODUCTION_LOAD_TEST",
        "LOADTEST_PROFILE",
        "LOADTEST_WORKLOAD",
        "LOADTEST_USERS",
    ):
        monkeypatch.delenv(key, raising=False)
    cfg = load_config_from_env()
    assert cfg.env == "local"
    assert cfg.users == 10
    assert cfg.spawn_rate == 2.0
    assert cfg.duration_seconds == 60
    assert cfg.allow_production_load_test is False
    assert cfg.anon_include_health is True

    monkeypatch.setenv("ANON_INCLUDE_HEALTH", "false")
    assert load_config_from_env().anon_include_health is False
    monkeypatch.delenv("ANON_INCLUDE_HEALTH", raising=False)

    monkeypatch.setenv("LOADTEST_USERS", "not-an-int")
    with pytest.raises(ValueError, match="integer"):
        load_config_from_env()


def test_guard_rejects_unknown_hosts_and_mismatched_env():
    # Unknown local host rejected
    with pytest.raises(SafetyGuardError, match="Unknown local host"):
        validate_environment(LoadTestConfig(env="local", host="https://evil.example.com"))

    # Production host rejected when env=local
    with pytest.raises(SafetyGuardError, match="Refusing to target production host"):
        validate_environment(
            LoadTestConfig(env="local", host="https://url-shortener-backend-lrz2.onrender.com")
        )

    # Staging without explicit ALLOWED_STAGING_HOSTS fails closed
    with pytest.raises(SafetyGuardError, match="ALLOWED_STAGING_HOSTS"):
        validate_environment(LoadTestConfig(env="staging", host="https://staging.example.com"))

    # Staging/production overlap fails closed
    with pytest.raises(SafetyGuardError, match="Ambiguous"):
        validate_environment(
            LoadTestConfig(
                env="staging",
                host="https://shared.example.com",
                allowed_staging_hosts=frozenset({"shared.example.com"}),
                allowed_production_hosts=frozenset({"shared.example.com"}),
            )
        )

    # Staging stress requires explicit confirmation
    with pytest.raises(SafetyGuardError, match="CONFIRM_STAGING_STRESS"):
        validate_environment(
            LoadTestConfig(
                env="staging",
                host="https://staging.example.com",
                allowed_staging_hosts=frozenset({"staging.example.com"}),
                profile="stress",
                users=100,
                spawn_rate=5.0,
                duration_seconds=120,
                confirm_staging_stress=False,
            )
        )

    # Valid confirmed staging stress passes
    assert (
        validate_environment(
            LoadTestConfig(
                env="staging",
                host="https://staging.example.com",
                allowed_staging_hosts=frozenset({"staging.example.com"}),
                profile="stress",
                users=100,
                spawn_rate=5.0,
                duration_seconds=120,
                confirm_staging_stress=True,
            )
        )
        == "staging.example.com"
    )


def test_guard_enforces_strict_production_caps():
    base = {
        "env": "production",
        "host": "https://url-shortener-backend-lrz2.onrender.com",
        "profile": "prod_smoke",
        "workload": "anonymous",
        "users": 5,
        "spawn_rate": 1.0,
        "duration_seconds": 60,
        "max_created_links_per_run": 0,
        "allow_production_load_test": True,
    }

    # Missing explicit opt-in rejected
    with pytest.raises(SafetyGuardError, match="ALLOW_PRODUCTION_LOAD_TEST"):
        validate_environment(LoadTestConfig(**{**base, "allow_production_load_test": False}))

    # Unknown production host rejected
    with pytest.raises(SafetyGuardError, match="Unknown production host"):
        validate_environment(LoadTestConfig(**{**base, "host": "https://other.onrender.com"}))

    # HTTP (non-TLS) rejected in production
    with pytest.raises(SafetyGuardError, match="https://"):
        validate_environment(LoadTestConfig(**{**base, "host": "http://url-shortener-backend-lrz2.onrender.com"}))

    # Disallowed profiles (stress, soak, baseline, light, moderate, spike)
    for prof in ("baseline", "light", "moderate", "stress", "spike", "soak"):
        with pytest.raises(SafetyGuardError, match="forbidden in production"):
            validate_environment(LoadTestConfig(**{**base, "profile": prof}))

    # Users > 5 rejected
    with pytest.raises(SafetyGuardError, match="capped at 5 users"):
        validate_environment(LoadTestConfig(**{**base, "users": 6}))

    # Spawn rate > 1/s rejected
    with pytest.raises(SafetyGuardError, match="spawn rate"):
        validate_environment(LoadTestConfig(**{**base, "spawn_rate": 2.0}))

    # Duration > 60s rejected
    with pytest.raises(SafetyGuardError, match="capped at 60s"):
        validate_environment(LoadTestConfig(**{**base, "duration_seconds": 61}))

    # Write workload rejected in production
    with pytest.raises(SafetyGuardError, match="read-only"):
        validate_environment(LoadTestConfig(**{**base, "workload": "mixed"}))

    # Non-zero link creation cap rejected in production
    with pytest.raises(SafetyGuardError, match="Write operations are disabled"):
        validate_environment(LoadTestConfig(**{**base, "max_created_links_per_run": 1}))

    # Exact safe prod smoke passes
    assert validate_environment(LoadTestConfig(**base)) == "url-shortener-backend-lrz2.onrender.com"


def test_thresholds_auto_stop_and_verdict(tmp_path: Path):
    th = ThresholdConfig(
        max_failure_rate_pct=1.0,
        auto_stop_failure_rate_pct=5.0,
        max_p95_redirect_ms=500.0,
        max_p99_redirect_ms=1000.0,
        emergency_p95_ms=2000.0,
        max_5xx_before_stop=5,
        max_conn_errors_before_stop=5,
        min_requests_before_stop=10,
    )
    tel = RunTelemetry()
    for _ in range(18):
        tel.record_request(status_code=307, exception=None)
    for _ in range(2):
        tel.record_request(status_code=503, exception=RuntimeError("boom"))
    reason = check_auto_stop(tel, th)
    assert reason is not None and "Failure rate" in reason

    # Explicit stop file triggers stop immediately
    stop_f = tmp_path / "STOP"
    stop_f.write_text("halt", encoding="utf-8")
    assert check_auto_stop(RunTelemetry(), th, stop_file=str(stop_f)) is not None

    # Verdict matrix
    assert evaluate_verdict(
        total_requests=100,
        failure_rate_pct=0.0,
        redirect_p95_ms=120.0,
        redirect_p99_ms=250.0,
        http_5xx_count=0,
        connection_errors=0,
        stop_triggered=False,
        thresholds=th,
    )[0] == "PASS"
    assert evaluate_verdict(
        total_requests=100,
        failure_rate_pct=1.5,
        redirect_p95_ms=600.0,
        redirect_p99_ms=900.0,
        http_5xx_count=0,
        connection_errors=0,
        stop_triggered=False,
        thresholds=th,
    )[0] == "WARNING"
    assert evaluate_verdict(
        total_requests=100,
        failure_rate_pct=6.0,
        redirect_p95_ms=100.0,
        redirect_p99_ms=200.0,
        http_5xx_count=2,
        connection_errors=0,
        stop_triggered=True,
        thresholds=th,
    )[0] == "FAIL"


def test_secret_redaction_and_report_generation(tmp_path: Path):
    raw = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig "
        "key=stb_12345678_supersecretvalue "
        "redis=rediss://default:topsecretpass@host.upstash.io:6379 "
        "pg=postgresql+asyncpg://postgres:pgsecret@db:5432/app "
        "custom=my_custom_pw_99"
    )
    cleaned = redact_secrets(raw, extra_secrets=("my_custom_pw_99",))
    for leak in ("eyJhbGciOiJIUzI1NiJ9", "supersecretvalue", "topsecretpass", "pgsecret", "my_custom_pw_99"):
        assert leak not in cleaned

    cfg = LoadTestConfig(
        env="local",
        host="http://127.0.0.1:8000",
        profile="smoke",
        workload="anonymous",
        users=5,
        spawn_rate=1.0,
        duration_seconds=60,
        test_user_password="unit_test_secret_password",
    )
    tel = RunTelemetry()
    for _ in range(10):
        tel.record_request(status_code=307, exception=None)
    summary = build_summary_payload(
        cfg=cfg,
        telemetry=tel,
        endpoint_rows=[
            {
                "method": "GET",
                "name": "GET /{short_code} [anon]",
                "requests": 10,
                "failures": 0,
                "rps": 5.0,
                "avg_ms": 12.3,
                "median_ms": 11.0,
                "p50_ms": 11.0,
                "p90_ms": 18.0,
                "p95_ms": 20.0,
                "p99_ms": 22.0,
                "max_ms": 25.0,
            }
        ],
        started_at_iso=datetime.now(UTC).isoformat(),
        finished_at_iso=datetime.now(UTC).isoformat(),
        duration_seconds=2.0,
        user_classes=["AnonymousRedirectUser"],
    )
    assert summary["verdict"] == "PASS"
    assert summary["resource_metrics"]["backend_cpu_pct"] == "NOT AVAILABLE"

    run_dir = make_run_report_dir(tmp_path, "local", "smoke", now=datetime(2026, 12, 25, 18, 0, 0, tzinfo=UTC))
    assert run_dir.name == "2026-12-25_180000_local_smoke"
    paths = write_reports(run_dir, summary, secrets=cfg.secret_values())
    parsed = json.loads(paths["summary_json"].read_text(encoding="utf-8"))
    md = paths["summary_md"].read_text(encoding="utf-8")
    assert parsed["verdict"] == "PASS"
    assert "Verdict: **PASS**" in md
    assert "NOT AVAILABLE" in md
    assert "unit_test_secret_password" not in md


def test_fixtures_zipf_and_safe_cleanup_registry(tmp_path: Path):
    seed = tmp_path / "codes.json"
    seed.write_text(
        json.dumps(
            {
                "expected_location_prefix": "https://example.com/lt/",
                "hot_codes": ["hot1", "hot2", "hot1"],
                "less_frequent_codes": ["cold1"],
            }
        ),
        encoding="utf-8",
    )
    cfg = LoadTestConfig(short_codes_file=str(seed))
    fx = load_fixtures(cfg)
    assert fx.hot_codes == ["hot1", "hot2"]
    assert fx.less_frequent_codes == ["cold1"]
    assert fx.pick_redirect_code(1.0) in {"hot1", "hot2"}
    assert fx.pick_redirect_code(0.0) == "cold1"
    assert build_zipf_cdf(3)[-1] == 1.0

    # Bounded write cap prevents unbounded DB creation
    assert fx.try_reserve_create_slot(2, 1) is True
    assert fx.try_reserve_create_slot(2, 1) is True
    assert fx.try_reserve_create_slot(2, 1) is False
    fx.release_create_slot(1)
    assert fx.try_reserve_create_slot(2, 1) is True

    fx.record_created_codes(["owned1", "owned2", "owned1"])
    assert fx.snapshot_created_codes() == ["owned1", "owned2"]
    fx.remove_created_codes(["owned1"])
    assert fx.snapshot_created_codes() == ["owned2"]

    # Production cleanup fixture refuses non-owned codes when empty
    empty_fx = TestFixtures()
    assert empty_fx.pick_owned_created_code() is None
    assert empty_fx.pick_expired_code() is None

    # Expired codes load cleanly and edge_cases workload is allowed locally (blocked in prod)
    seed.write_text(
        json.dumps({"hot_codes": ["h1"], "less_frequent_codes": ["c1"], "expired_codes": ["e1", "e1", "e2"]}),
        encoding="utf-8",
    )
    fx2 = load_fixtures(LoadTestConfig(short_codes_file=str(seed)))
    assert fx2.expired_codes == ["e1", "e2"]
    assert fx2.pick_expired_code() in {"e1", "e2"}
    assert (
        validate_environment(LoadTestConfig(env="local", host="http://127.0.0.1:8000", workload="edge_cases"))
        == "127.0.0.1"
    )
    with pytest.raises(SafetyGuardError, match="read-only"):
        validate_environment(
            LoadTestConfig(
                env="production",
                host="https://url-shortener-backend-lrz2.onrender.com",
                profile="prod_smoke",
                workload="edge_cases",
                users=5,
                spawn_rate=1.0,
                duration_seconds=60,
                max_created_links_per_run=0,
                allow_production_load_test=True,
            )
        )


def test_distributed_compose_nginx_host_and_worker_guard():
    # Without explicit allowlist entry, nginx hostname fails closed
    with pytest.raises(SafetyGuardError, match="Unknown local host"):
        validate_environment(LoadTestConfig(env="local", host="http://nginx:80"))

    # Opt-in Compose override sets ALLOWED_LOCAL_HOSTS=nginx,api
    assert (
        validate_environment(
            LoadTestConfig(
                env="local",
                host="http://nginx:80",
                allowed_local_hosts=frozenset({"nginx", "api"}),
            )
        )
        == "nginx"
    )

    from loadtest.locust.locustfile import _is_worker_runner

    class WorkerRunner:
        pass

    class MasterRunner:
        pass

    class FakeEnv:
        def __init__(self, runner):
            self.runner = runner

    assert _is_worker_runner(FakeEnv(WorkerRunner())) is True
    assert _is_worker_runner(FakeEnv(MasterRunner())) is False
    assert _is_worker_runner(FakeEnv(None)) is False


def test_distributed_watchdog_master_only_and_worker_telemetry_merge():
    """Regression test for Run #9 early exit (250/500/1000 VUs): workers never quit the cluster."""
    import threading
    import time

    from loadtest.locust.config import ThresholdConfig
    from loadtest.locust.listeners.thresholds import start_watchdog_thread
    from loadtest.locust.locustfile import (
        _RUN_STATE,
        _on_report_to_master,
        _on_worker_report,
    )

    class _FakeStatsTotal:
        num_requests = 50
        num_failures = 0

        @staticmethod
        def get_response_time_percentile(p: float) -> float:
            return 3500.0 if p == 0.95 else 500.0

    class _FakeStats:
        total = _FakeStatsTotal()

    class WorkerRunner:
        def __init__(self) -> None:
            self.quit_called = False

        def quit(self) -> None:
            self.quit_called = True

    class MasterRunner:
        def __init__(self) -> None:
            self.quit_called = False

        def quit(self) -> None:
            self.quit_called = True

    class _FakeEnv:
        def __init__(self, runner) -> None:
            self.runner = runner
            self.stats = _FakeStats()

    # Defense-in-depth: even if started directly on WorkerRunner, watchdog never calls quit()
    w_runner = WorkerRunner()
    w_tel = RunTelemetry()
    w_stop = threading.Event()
    t_w = start_watchdog_thread(
        environment=_FakeEnv(w_runner),
        telemetry=w_tel,
        thresholds=ThresholdConfig(emergency_p95_ms=2000.0, min_requests_before_stop=20),
        stop_event=w_stop,
        host="http://nginx:80",
        collect_ops_stats=False,
        ops_stats_interval_seconds=15.0,
        stop_file="",
    )
    time.sleep(0.15)
    w_stop.set()
    t_w.join(timeout=2.0)
    assert w_runner.quit_called is False

    # MasterRunner DOES coordinate emergency stop and records exact reason
    m_runner = MasterRunner()
    m_tel = RunTelemetry()
    m_stop = threading.Event()
    t_m = start_watchdog_thread(
        environment=_FakeEnv(m_runner),
        telemetry=m_tel,
        thresholds=ThresholdConfig(emergency_p95_ms=2000.0, min_requests_before_stop=20),
        stop_event=m_stop,
        host="http://nginx:80",
        collect_ops_stats=False,
        ops_stats_interval_seconds=15.0,
        stop_file="",
    )
    t_m.join(timeout=2.0)
    m_stop.set()
    assert m_runner.quit_called is True
    assert m_tel.stop_triggered is True
    assert "3500.0 ms" in m_tel.stop_reason

    # Worker telemetry delta ships via report_to_master and merges cleanly on master without double-counting
    worker_tel = RunTelemetry()
    worker_tel.record_request(status_code=307, exception=None)
    worker_tel.record_request(status_code=503, exception=RuntimeError("boom"))
    _RUN_STATE["telemetry"] = worker_tel
    payload: dict = {}
    _on_report_to_master("worker-1", payload)
    assert worker_tel.snapshot()["total_requests"] == 0

    master_tel = RunTelemetry()
    _RUN_STATE["telemetry"] = master_tel
    _on_worker_report("worker-1", payload)
    _on_worker_report("worker-1", {})
    snap = master_tel.snapshot()
    assert snap["total_requests"] == 2
    assert snap["failed_requests"] == 1
    assert snap["http_5xx_count"] == 1
    assert snap["status_counts"] == {"307": 1, "503": 1}


def test_overall_percentiles_and_early_exit_distinction():
    cfg = LoadTestConfig(env="local", host="http://127.0.0.1:8000", profile="moderate", duration_seconds=60)
    tel = RunTelemetry()
    for _ in range(100):
        tel.record_request(status_code=307, exception=None)

    summary_early = build_summary_payload(
        cfg=cfg,
        telemetry=tel,
        endpoint_rows=[
            {
                "method": "GET",
                "name": "GET /{short_code} [mixed]",
                "requests": 95,
                "failures": 0,
                "rps": 19.0,
                "avg_ms": 10.0,
                "median_ms": 9.0,
                "p50_ms": 9.0,
                "p90_ms": 20.0,
                "p95_ms": 30.0,
                "p99_ms": 50.0,
                "max_ms": 60.0,
            },
            {
                "method": "GET",
                "name": "GET /api/analytics/summary",
                "requests": 5,
                "failures": 0,
                "rps": 1.0,
                "avg_ms": 900.0,
                "median_ms": 900.0,
                "p50_ms": 900.0,
                "p90_ms": 1200.0,
                "p95_ms": 1500.0,
                "p99_ms": 1600.0,
                "max_ms": 1600.0,
            },
        ],
        started_at_iso=datetime.now(UTC).isoformat(),
        finished_at_iso=datetime.now(UTC).isoformat(),
        duration_seconds=5.5,
        user_classes=["MixedTrafficUser"],
        overall_percentiles={
            "avg_ms": 54.5,
            "p50_ms": 10.0,
            "p90_ms": 40.0,
            "p95_ms": 120.0,
            "p99_ms": 900.0,
            "max_ms": 1600.0,
        },
        early_exit=True,
    )
    assert summary_early["overall"]["p50_ms"] == 10.0
    assert summary_early["overall"]["p95_ms"] == 120.0
    assert summary_early["completion_status"] == "EARLY_EXIT"
    assert summary_early["early_exit"] is True
    assert summary_early["verdict"] == "FAIL"
