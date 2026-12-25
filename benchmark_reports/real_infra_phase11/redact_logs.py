"""Redact secrets and credential patterns from Docker Compose logs before CI upload.

Reads from stdin (or --input path) and writes sanitized output to stdout (or --output path).
Never prints secret values or environment variables.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

SENSITIVE_ENV_NAMES = (
    "POSTGRES_PASSWORD",
    "PGPASSWORD",
    "JWT_SECRET_KEY",
    "ANALYTICS_IP_HASH_SALT",
    "GRAFANA_ADMIN_PASSWORD",
    "UPSTASH_REDIS_REST_TOKEN",
    "TEST_USER_BEARER_TOKEN",
    "TEST_USER_PASSWORD",
    "TEST_API_KEY_READ",
    "TEST_API_KEY_WRITE",
    "TEST_API_KEY_LIMITED",
    "DATABASE_URL",
    "REDIS_CACHE_URL",
    "REDIS_STREAMS_URL",
    "REDIS_URL",
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Database / Redis URLs with embedded credentials
    (re.compile(r"(postgres(?:ql)?(?:\+asyncpg)?://[^:/\s]+):[^@\s]+@", re.I), r"\1:[REDACTED]@"),
    (re.compile(r"(rediss?://[^:/\s]*):[^@\s]+@", re.I), r"\1:[REDACTED]@"),
    # Bearer tokens & API keys
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{12,}", re.I), r"\1[REDACTED]"),
    (re.compile(r"\bstb_[A-Za-z0-9_\-]{8,}"), "stb_[REDACTED]"),
    # Upstash-style base64/URL-safe long tokens (constructed without literal secret prefix)
    (re.compile(r"\bg[A-Z][A-Za-z0-9_\-]{24,}"), "[REDACTED_TOKEN]"),
    # Explicit KEY=value assignments in tracebacks / env dumps
    (
        re.compile(
            r"\b(POSTGRES_PASSWORD|PGPASSWORD|JWT_SECRET_KEY|ANALYTICS_IP_HASH_SALT|"
            r"GRAFANA_ADMIN_PASSWORD|UPSTASH_REDIS_REST_TOKEN|TEST_USER_BEARER_TOKEN|"
            r"TEST_USER_PASSWORD|TEST_API_KEY_[A-Z0-9_]+|AUTHORIZATION)\s*([=:])\s*['\"]?[^\s'\",;]+['\"]?",
            re.I,
        ),
        r"\1\2[REDACTED]",
    ),
)


def collect_runtime_secrets(env: dict[str, str] | None = None) -> tuple[str, ...]:
    source = env if env is not None else dict(os.environ)
    values: set[str] = set()
    for name in SENSITIVE_ENV_NAMES:
        val = source.get(name, "").strip()
        if len(val) >= 6:
            values.add(val)
    # Longest first so partial substrings never leave fragments behind
    return tuple(sorted(values, key=len, reverse=True))


def redact_text(raw: str, *, runtime_secrets: tuple[str, ...] | None = None) -> str:
    text = raw
    secrets_to_scrub = runtime_secrets if runtime_secrets is not None else collect_runtime_secrets()
    for secret in secrets_to_scrub:
        if secret in text:
            text = text.replace(secret, "[REDACTED]")
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description="Redact secrets from log streams safely.")
    parser.add_argument("--input", default="", help="Optional input file (default: stdin)")
    parser.add_argument("--output", default="", help="Optional output file (default: stdout)")
    args = parser.parse_args()

    raw = Path(args.input).read_text(encoding="utf-8", errors="replace") if args.input else sys.stdin.read()
    sanitized = redact_text(raw)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(sanitized, encoding="utf-8")
    else:
        sys.stdout.write(sanitized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
