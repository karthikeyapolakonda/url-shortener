"""Fail-closed environment guard protecting production Render/Neon/Upstash resources."""

from __future__ import annotations

from urllib.parse import urlsplit

from .config import LoadTestConfig

VALID_ENVIRONMENTS = frozenset({"local", "staging", "production"})
VALID_WORKLOADS = frozenset({"anonymous", "authenticated", "api_key", "mixed", "analytics", "edge_cases"})
DISALLOWED_PROD_PROFILES = frozenset({"baseline", "light", "moderate", "stress", "spike", "soak"})
PROD_ALLOWED_PROFILES = frozenset({"smoke", "prod_smoke"})

PROD_MAX_USERS = 5
PROD_MAX_SPAWN_RATE = 1.0
PROD_MAX_DURATION_SECONDS = 60


class SafetyGuardError(RuntimeError):
    """Raised whenever a load-test configuration violates safety rules."""


def extract_hostname(host_url: str) -> tuple[str, str]:
    parts = urlsplit(host_url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise SafetyGuardError(f"Invalid LOCUST_HOST URL {host_url!r}: must start with http:// or https://")
    return scheme, parts.hostname.lower()


def validate_environment(cfg: LoadTestConfig) -> str:
    """Validate environment, host allowlist, opt-in flags, and hard profile caps.

    Fails closed on any ambiguity, unknown host, or staging/production overlap.
    Returns the normalized hostname if valid.
    """
    if cfg.env not in VALID_ENVIRONMENTS:
        raise SafetyGuardError(
            f"Invalid LOADTEST_ENV={cfg.env!r}. Must be one of: {sorted(VALID_ENVIRONMENTS)}."
        )

    if cfg.workload not in VALID_WORKLOADS:
        raise SafetyGuardError(
            f"Invalid LOADTEST_WORKLOAD={cfg.workload!r}. Must be one of: {sorted(VALID_WORKLOADS)}."
        )

    if cfg.wait_max_seconds < cfg.wait_min_seconds:
        raise SafetyGuardError("WAIT_MAX_SECONDS must be >= WAIT_MIN_SECONDS.")

    if not (0.0 <= cfg.hot_code_probability <= 1.0):
        raise SafetyGuardError("HOT_CODE_PROBABILITY must be between 0.0 and 1.0.")

    scheme, hostname = extract_hostname(cfg.host)

    # Never allow staging and production allowlists to overlap (fail closed).
    overlap = cfg.allowed_staging_hosts & cfg.allowed_production_hosts
    if overlap:
        raise SafetyGuardError(
            f"Ambiguous host configuration: {sorted(overlap)} appears in both staging and production allowlists."
        )

    if cfg.env == "local":
        if hostname in cfg.allowed_production_hosts:
            raise SafetyGuardError(
                f"Refusing to target production host {hostname!r} while LOADTEST_ENV=local."
            )
        if hostname not in cfg.allowed_local_hosts:
            raise SafetyGuardError(
                f"Unknown local host {hostname!r}. Allowed local hosts: {sorted(cfg.allowed_local_hosts)}."
            )
        if cfg.profile in {"stress", "soak"} and not cfg.confirm_staging_stress:
            raise SafetyGuardError(
                f"Profile {cfg.profile!r} requires explicit CONFIRM_STAGING_STRESS=true even locally."
            )
        return hostname

    if cfg.env == "staging":
        if hostname in cfg.allowed_production_hosts:
            raise SafetyGuardError(
                f"Refusing to target production host {hostname!r} while LOADTEST_ENV=staging."
            )
        if not cfg.allowed_staging_hosts:
            raise SafetyGuardError(
                "ALLOWED_STAGING_HOSTS must be explicitly configured when LOADTEST_ENV=staging (fail closed)."
            )
        if hostname not in cfg.allowed_staging_hosts:
            raise SafetyGuardError(
                f"Unknown staging host {hostname!r}. Allowed staging hosts: {sorted(cfg.allowed_staging_hosts)}."
            )
        if scheme != "https" and hostname not in cfg.allowed_local_hosts:
            raise SafetyGuardError(f"Staging host {hostname!r} must use https://.")
        if cfg.profile in {"stress", "spike"} and not cfg.confirm_staging_stress:
            raise SafetyGuardError(
                f"Staging {cfg.profile!r} testing requires explicit CONFIRM_STAGING_STRESS=true."
            )
        return hostname

    # --- Production smoke-only strict guardrails ---
    if not cfg.allow_production_load_test:
        raise SafetyGuardError(
            "Production load testing is disabled by default. "
            "Set ALLOW_PRODUCTION_LOAD_TEST=true only for an explicitly approved 5-user smoke test."
        )
    if scheme != "https":
        raise SafetyGuardError("Production host must use https://.")
    if hostname not in cfg.allowed_production_hosts:
        raise SafetyGuardError(
            f"Unknown production host {hostname!r}. Allowed production hosts: {sorted(cfg.allowed_production_hosts)}."
        )
    if cfg.profile in DISALLOWED_PROD_PROFILES or cfg.profile not in PROD_ALLOWED_PROFILES:
        raise SafetyGuardError(
            f"Profile {cfg.profile!r} is forbidden in production. Only {sorted(PROD_ALLOWED_PROFILES)} are allowed."
        )
    if cfg.users > PROD_MAX_USERS:
        raise SafetyGuardError(
            f"Production smoke test capped at {PROD_MAX_USERS} users (requested {cfg.users})."
        )
    if cfg.spawn_rate > PROD_MAX_SPAWN_RATE:
        raise SafetyGuardError(
            f"Production smoke test capped at {PROD_MAX_SPAWN_RATE}/s spawn rate (requested {cfg.spawn_rate}/s)."
        )
    if cfg.duration_seconds > PROD_MAX_DURATION_SECONDS:
        raise SafetyGuardError(
            f"Production smoke test capped at {PROD_MAX_DURATION_SECONDS}s duration "
            f"(requested {cfg.duration_seconds}s)."
        )
    if cfg.workload != "anonymous":
        raise SafetyGuardError(
            f"Only read-only LOADTEST_WORKLOAD=anonymous is permitted in production (got {cfg.workload!r})."
        )
    if cfg.max_created_links_per_run > 0:
        raise SafetyGuardError(
            "Write operations are disabled in production smoke tests (MAX_CREATED_LINKS_PER_RUN must be 0)."
        )
    return hostname
