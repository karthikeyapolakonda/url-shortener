"""Typed configuration loader for the Locust load-testing framework.

All secrets are sourced strictly from environment variables and redacted before
appearing in reports or logs. Defaults are conservative and never point at production.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

EnvironmentName = Literal["local", "staging", "production"]
ProfileName = Literal["smoke", "prod_smoke", "baseline", "light", "moderate", "stress", "soak", "custom"]
WorkloadName = Literal["anonymous", "authenticated", "api_key", "mixed", "analytics"]

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_REPORTS_DIR = BASE_DIR / "reports"
DEFAULT_PRODUCTION_HOSTS = frozenset({"url-shortener-backend-lrz2.onrender.com"})
DEFAULT_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "host.docker.internal"})

_DURATION_PART_RE = re.compile(r"(\d+)\s*([smhd]?)", re.I)


def parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_host_set(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    out: set[str] = set()
    for item in raw.split(","):
        cleaned = item.strip().lower()
        if not cleaned:
            continue
        if "://" in cleaned:
            from urllib.parse import urlsplit

            cleaned = (urlsplit(cleaned).hostname or "").lower()
        elif ":" in cleaned and not cleaned.startswith("["):
            cleaned = cleaned.split(":", 1)[0]
        if cleaned:
            out.add(cleaned)
    return frozenset(out)


def parse_duration_seconds(raw: str | int | float | None, default: int = 60) -> int:
    """Parse Locust duration strings like '60', '60s', '3m', '1h30m', '2m30s'."""
    if raw is None or raw == "":
        return default
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    text = str(raw).strip().lower()
    if not text:
        return default
    if text.isdigit():
        return int(text)
    total = 0
    matched_len = 0
    for m in _DURATION_PART_RE.finditer(text):
        if m.group(0) == "":
            continue
        matched_len += len(m.group(0))
        num = int(m.group(1))
        unit = m.group(2) or "s"
        mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
        total += num * mult
    if matched_len != len(re.sub(r"\s+", "", text)) or total <= 0:
        raise ValueError(f"Invalid duration specification: {raw!r}")
    return total


def _parse_int_env(name: str, default: int, *, min_value: int = 0) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if val < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {val}")
    return val


def _parse_float_env(name: str, default: float, *, min_value: float = 0.0) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if val < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {val}")
    return val


@dataclass(frozen=True, slots=True)
class ThresholdConfig:
    max_failure_rate_pct: float = 1.0
    auto_stop_failure_rate_pct: float = 5.0
    max_p95_redirect_ms: float = 500.0
    max_p99_redirect_ms: float = 1000.0
    emergency_p95_ms: float = 2000.0
    max_5xx_before_stop: int = 10
    max_conn_errors_before_stop: int = 10
    min_requests_before_stop: int = 20


@dataclass(frozen=True, slots=True)
class MixedWeights:
    redirect: int = 75
    auth_read: int = 10
    link_create: int = 8
    analytics_read: int = 4
    update_or_bulk: int = 3


@dataclass(frozen=True, slots=True)
class LoadTestConfig:
    env: str = "local"
    host: str = "http://127.0.0.1:8000"
    profile: str = "smoke"
    workload: str = "anonymous"
    users: int = 10
    spawn_rate: float = 2.0
    duration_seconds: int = 60

    allow_production_load_test: bool = False
    confirm_staging_stress: bool = False
    allowed_local_hosts: frozenset[str] = DEFAULT_LOCAL_HOSTS
    allowed_staging_hosts: frozenset[str] = field(default_factory=frozenset)
    allowed_production_hosts: frozenset[str] = DEFAULT_PRODUCTION_HOSTS

    # Test data & isolation
    short_codes_file: str = ""
    hot_short_codes: tuple[str, ...] = ()
    cold_sample_codes: tuple[str, ...] = ()
    hot_code_probability: float = 0.80
    expected_location_prefix: str = ""
    max_created_links_per_run: int = 50
    cleanup_created_links: bool = True
    bulk_batch_size: int = 5

    # Dedicated test-account credentials (never logged or written to reports)
    test_user_email: str = ""
    test_user_password: str = ""
    test_user_bearer_token: str = ""
    api_key_read: str = ""
    api_key_write: str = ""
    api_key_limited: str = ""
    api_key_invalid: str = "stb_invalid_loadtest_sentinel"

    # Wait times & telemetry
    wait_min_seconds: float = 0.5
    wait_max_seconds: float = 2.0
    anon_include_health: bool = True
    request_timeout_seconds: float = 10.0
    collect_ops_stats: bool = False
    ops_stats_interval_seconds: float = 15.0
    stop_file: str = ""
    reports_dir: Path = DEFAULT_REPORTS_DIR

    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)
    mixed_weights: MixedWeights = field(default_factory=MixedWeights)

    def secret_values(self) -> tuple[str, ...]:
        """Return non-empty secret strings to scrub from logs and reports."""
        candidates = (
            self.test_user_password,
            self.test_user_bearer_token,
            self.api_key_read,
            self.api_key_write,
            self.api_key_limited,
        )
        return tuple(s for s in candidates if s and len(s) >= 6)


def _split_csv(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def load_config_from_env(
    *,
    host_override: str | None = None,
    users_override: int | None = None,
    spawn_rate_override: float | None = None,
    duration_override: str | int | None = None,
) -> LoadTestConfig:
    env = os.environ.get("LOADTEST_ENV", "local").strip().lower()
    host = (host_override or os.environ.get("LOCUST_HOST") or "http://127.0.0.1:8000").strip().rstrip("/")
    profile = os.environ.get("LOADTEST_PROFILE", "smoke").strip().lower()
    default_workload = "anonymous" if env == "production" else "mixed"
    workload = os.environ.get("LOADTEST_WORKLOAD", default_workload).strip().lower()

    users = users_override if users_override is not None else _parse_int_env("LOADTEST_USERS", 10, min_value=1)
    spawn_rate = (
        float(spawn_rate_override)
        if spawn_rate_override is not None
        else _parse_float_env("LOADTEST_SPAWN_RATE", 2.0, min_value=0.1)
    )
    duration_raw = duration_override if duration_override is not None else os.environ.get("LOADTEST_DURATION", "60s")
    duration_seconds = parse_duration_seconds(duration_raw, default=60)

    local_hosts = DEFAULT_LOCAL_HOSTS | parse_host_set(os.environ.get("ALLOWED_LOCAL_HOSTS"))
    staging_hosts = parse_host_set(os.environ.get("ALLOWED_STAGING_HOSTS"))
    prod_hosts = DEFAULT_PRODUCTION_HOSTS | parse_host_set(os.environ.get("ALLOWED_PRODUCTION_HOSTS"))

    default_max_links = 0 if env == "production" else 50
    reports_raw = os.environ.get("LOADTEST_REPORTS_DIR")

    return LoadTestConfig(
        env=env,
        host=host,
        profile=profile,
        workload=workload,
        users=users,
        spawn_rate=spawn_rate,
        duration_seconds=duration_seconds,
        allow_production_load_test=parse_bool(os.environ.get("ALLOW_PRODUCTION_LOAD_TEST"), False),
        confirm_staging_stress=parse_bool(os.environ.get("CONFIRM_STAGING_STRESS"), False),
        allowed_local_hosts=local_hosts,
        allowed_staging_hosts=staging_hosts,
        allowed_production_hosts=prod_hosts,
        short_codes_file=os.environ.get("SHORT_CODES_FILE", "").strip(),
        hot_short_codes=_split_csv(os.environ.get("HOT_SHORT_CODES")),
        cold_sample_codes=_split_csv(os.environ.get("COLD_SAMPLE_CODES")),
        hot_code_probability=_parse_float_env("HOT_CODE_PROBABILITY", 0.80, min_value=0.0),
        expected_location_prefix=os.environ.get("EXPECTED_LOCATION_PREFIX", "").strip(),
        max_created_links_per_run=_parse_int_env("MAX_CREATED_LINKS_PER_RUN", default_max_links, min_value=0),
        cleanup_created_links=parse_bool(os.environ.get("CLEANUP_CREATED_LINKS"), True),
        bulk_batch_size=_parse_int_env("BULK_BATCH_SIZE", 5, min_value=1),
        test_user_email=os.environ.get("TEST_USER_EMAIL", "").strip(),
        test_user_password=os.environ.get("TEST_USER_PASSWORD", ""),
        test_user_bearer_token=os.environ.get("TEST_USER_BEARER_TOKEN", "").strip(),
        api_key_read=os.environ.get("TEST_API_KEY_READ", "").strip(),
        api_key_write=os.environ.get("TEST_API_KEY_WRITE", "").strip(),
        api_key_limited=os.environ.get("TEST_API_KEY_LIMITED", "").strip(),
        api_key_invalid=os.environ.get("TEST_API_KEY_INVALID", "stb_invalid_loadtest_sentinel").strip(),
        wait_min_seconds=_parse_float_env("WAIT_MIN_SECONDS", 0.5, min_value=0.0),
        wait_max_seconds=_parse_float_env("WAIT_MAX_SECONDS", 2.0, min_value=0.0),
        anon_include_health=parse_bool(os.environ.get("ANON_INCLUDE_HEALTH"), True),
        request_timeout_seconds=_parse_float_env("REQUEST_TIMEOUT_SECONDS", 10.0, min_value=1.0),
        collect_ops_stats=parse_bool(os.environ.get("COLLECT_OPS_STATS"), env != "production"),
        ops_stats_interval_seconds=_parse_float_env("OPS_STATS_INTERVAL_SECONDS", 15.0, min_value=5.0),
        stop_file=os.environ.get("LOADTEST_STOP_FILE", "").strip(),
        reports_dir=Path(reports_raw) if reports_raw else DEFAULT_REPORTS_DIR,
        thresholds=ThresholdConfig(
            max_failure_rate_pct=_parse_float_env("MAX_FAILURE_RATE_PCT", 1.0, min_value=0.0),
            auto_stop_failure_rate_pct=_parse_float_env("AUTO_STOP_FAILURE_RATE_PCT", 5.0, min_value=0.1),
            max_p95_redirect_ms=_parse_float_env("MAX_P95_REDIRECT_MS", 500.0, min_value=1.0),
            max_p99_redirect_ms=_parse_float_env("MAX_P99_REDIRECT_MS", 1000.0, min_value=1.0),
            emergency_p95_ms=_parse_float_env("EMERGENCY_P95_MS", 2000.0, min_value=1.0),
            max_5xx_before_stop=_parse_int_env("MAX_5XX_BEFORE_STOP", 10, min_value=1),
            max_conn_errors_before_stop=_parse_int_env("MAX_CONN_ERRORS_BEFORE_STOP", 10, min_value=1),
            min_requests_before_stop=_parse_int_env("MIN_REQUESTS_BEFORE_STOP", 20, min_value=1),
        ),
        mixed_weights=MixedWeights(
            redirect=_parse_int_env("MIX_WEIGHT_REDIRECT", 75, min_value=0),
            auth_read=_parse_int_env("MIX_WEIGHT_AUTH_READ", 10, min_value=0),
            link_create=_parse_int_env("MIX_WEIGHT_LINK_CREATE", 8, min_value=0),
            analytics_read=_parse_int_env("MIX_WEIGHT_ANALYTICS_READ", 4, min_value=0),
            update_or_bulk=_parse_int_env("MIX_WEIGHT_UPDATE_OR_BULK", 3, min_value=0),
        ),
    )
