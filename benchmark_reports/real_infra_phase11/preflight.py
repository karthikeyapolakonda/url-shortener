"""Single cross-platform infrastructure preflight command for Stub URL Shortener.

Checks every Phase 13 readiness item WITHOUT installing software, modifying OS features,
exposing secrets, or touching live production hosts. Outputs a crisp PASS/WARNING/FAIL/BLOCKED
table and optionally writes JSON evidence.

Usage:
  python benchmark_reports/real_infra_phase11/preflight.py
  python benchmark_reports/real_infra_phase11/preflight.py --offline-only --json out.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


def _item(name: str, status: str, detail: str) -> dict[str, str]:
    return {"check": name, "status": status, "detail": detail}


def _tcp_open(host: str, port: int, timeout: float = 0.7) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _run(cmd: list[str], timeout: int = 8) -> tuple[int, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        out = (res.stdout or res.stderr).strip().splitlines()
        return res.returncode, out[0] if out else ""
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return 127, type(exc).__name__


def _check_memory_and_disk() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    disk = shutil.disk_usage(REPO_ROOT)
    free_gb = disk.free / (1024**3)
    d_status = "PASS" if free_gb >= 15.0 else ("WARNING" if free_gb >= 5.0 else "FAIL")
    out.append(_item("Disk space", d_status, f"{free_gb:.2f} GB free at repository drive"))

    try:
        import psutil

        vm = psutil.virtual_memory()
        tot_gb = vm.total / (1024**3)
        avail_gb = vm.available / (1024**3)
        m_status = "PASS" if avail_gb >= 6.0 else ("WARNING" if avail_gb >= 3.0 else "FAIL")
        out.append(_item("Available memory", m_status, f"{avail_gb:.2f} GB available / {tot_gb:.2f} GB total"))
    except ImportError:
        out.append(_item("Available memory", "WARNING", "psutil not installed; skipped RAM probe"))
    return out


def _check_docker() -> tuple[list[dict[str, str]], bool]:
    items: list[dict[str, str]] = []
    docker_bin = shutil.which("docker")
    if not docker_bin:
        items.append(_item("Docker engine", "BLOCKED", "docker CLI not found in PATH"))
        items.append(_item("Docker Compose", "BLOCKED", "Requires Docker CLI / Compose v2"))
        return items, False
    rc, ver = _run(["docker", "info", "--format", "{{.ServerVersion}} arch={{.Architecture}} cpus={{.NCPU}}"])
    if rc != 0:
        items.append(_item("Docker engine", "FAIL", f"docker CLI found but daemon unreachable ({ver})"))
        return items, False
    items.append(_item("Docker engine", "PASS", ver))

    rc_c, cver = _run(["docker", "compose", "version", "--short"])
    items.append(_item("Docker Compose", "PASS" if rc_c == 0 else "FAIL", cver or "unavailable"))
    return items, True


def _check_env_and_strict_mode() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    db_url = os.environ.get("DATABASE_URL", "")
    rc_url = os.environ.get("REDIS_CACHE_URL", os.environ.get("REDIS_URL", ""))
    rs_url = os.environ.get("REDIS_STREAMS_URL", os.environ.get("REDIS_URL", ""))
    strict_raw = os.environ.get("STRICT_INFRA_MODE", "").strip().lower()
    jwt_len = len(os.environ.get("JWT_SECRET_KEY", ""))

    if not db_url:
        items.append(_item("Env: DATABASE_URL", "WARNING", "Unset in current shell (docker-compose sets PG16)"))
    elif db_url.startswith("postgresql+asyncpg://"):
        items.append(_item("Env: DATABASE_URL", "PASS", "postgresql+asyncpg:// scheme configured (value redacted)"))
    elif db_url.startswith("sqlite"):
        items.append(_item("Env: DATABASE_URL", "WARNING", "SQLite configured (dev/test only, NOT production PG16)"))
    else:
        items.append(_item("Env: DATABASE_URL", "WARNING", "Unexpected scheme (value redacted)"))

    for label, val in (("Env: REDIS_CACHE_URL", rc_url), ("Env: REDIS_STREAMS_URL", rs_url)):
        if not val:
            items.append(_item(label, "WARNING", "Unset in current shell (docker-compose sets Redis 7)"))
        elif val.startswith(("redis://", "rediss://")):
            items.append(_item(label, "PASS", f"{val.split('://', 1)[0]}:// configured (value redacted)"))
        elif val.startswith("memory://"):
            items.append(_item(label, "WARNING", "memory:// emulation configured (NOT Redis 7)"))
        else:
            items.append(_item(label, "FAIL", "Invalid scheme (value redacted)"))

    if strict_raw in {"1", "true", "yes", "on"}:
        items.append(_item("STRICT_INFRA_MODE", "PASS", "true (rejects SQLite and memory://)"))
    else:
        items.append(_item("STRICT_INFRA_MODE", "WARNING", "Unset/false in shell (enabled in docker-compose.yml)"))

    if jwt_len == 0:
        items.append(_item("Env: JWT_SECRET_KEY", "WARNING", "Unset in shell (ephemeral/Compose value required)"))
    elif jwt_len >= 32:
        items.append(_item("Env: JWT_SECRET_KEY", "PASS", f"Set ({jwt_len} chars; redacted)"))
    else:
        items.append(_item("Env: JWT_SECRET_KEY", "FAIL", f"Too short ({jwt_len} chars; minimum 32)"))
    return items


def _check_migrations() -> dict[str, str]:
    mig_dir = BACKEND_DIR / "alembic" / "versions"
    files = sorted(p.name for p in mig_dir.glob("*.py") if not p.name.startswith("_"))
    if not files:
        return _item("Database migrations", "FAIL", "No Alembic migration files found")
    return _item("Database migrations", "PASS", f"{len(files)} revisions present (latest: {files[-1]})")


def _check_services(docker_up: bool, offline_only: bool) -> list[dict[str, str]]:
    targets = [
        ("PostgreSQL 16", "127.0.0.1", 5432),
        ("PgBouncer", "127.0.0.1", 6432),
        ("Redis 7 (cache)", "127.0.0.1", 6379),
        ("Redis 7 (streams)", "127.0.0.1", 6380),
        ("Nginx (API gateway)", "127.0.0.1", 8000),
        ("Prometheus", "127.0.0.1", 9090),
        ("Grafana", "127.0.0.1", 3001),
    ]
    items: list[dict[str, str]] = []
    for name, host, port in targets:
        if offline_only:
            items.append(_item(name, "BLOCKED", f"Skipped (--offline-only; target port {port})"))
            continue
        if _tcp_open(host, port):
            items.append(_item(name, "PASS", f"TCP reachable on {host}:{port}"))
        elif not docker_up:
            items.append(_item(name, "BLOCKED", f"Port {port} closed and Docker engine unavailable"))
        else:
            items.append(_item(name, "WARNING", f"Docker up, but {host}:{port} not listening yet"))
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="Stub URL Shortener Phase 13 Infrastructure Preflight")
    parser.add_argument("--offline-only", action="store_true", help="Skip live TCP service probes")
    parser.add_argument("--json", dest="json_out", default="", help="Optional path to save JSON report")
    args = parser.parse_args()

    arch = platform.machine().lower()
    is_arm64 = "arm64" in arch or "aarch64" in arch
    os_label = f"{platform.system()} {platform.release()} ({platform.machine()})"
    items: list[dict[str, str]] = [
        _item(
            "Host architecture",
            "PASS",
            f"{os_label} — {'ARM64 native multi-arch images supported' if is_arm64 else 'x86_64/other'}",
        )
    ]

    docker_items, docker_up = _check_docker()
    items.extend(docker_items)
    items.extend(_check_services(docker_up=docker_up, offline_only=args.offline_only))
    items.extend(_check_env_and_strict_mode())
    items.append(_check_migrations())
    items.extend(_check_memory_and_disk())

    counts: dict[str, int] = {"PASS": 0, "WARNING": 0, "FAIL": 0, "BLOCKED": 0}
    for row in items:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    print("=== Stub URL Shortener — Infrastructure Preflight Report ===")
    print(f"Timestamp (UTC): {datetime.now(UTC).isoformat()}")
    print(f"{'CHECK':<26} {'STATUS':<9} DETAIL")
    print("-" * 88)
    for row in items:
        print(f"{row['check']:<26} {row['status']:<9} {row['detail']}")
    print("-" * 88)
    print(
        f"Summary: PASS={counts['PASS']}  WARNING={counts['WARNING']}  "
        f"FAIL={counts['FAIL']}  BLOCKED={counts['BLOCKED']}"
    )

    payload: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "os": os_label,
        "python_version": sys.version.split()[0],
        "counts": counts,
        "checks": items,
    }
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Saved JSON report: {out_path}")

    return 1 if counts["FAIL"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
