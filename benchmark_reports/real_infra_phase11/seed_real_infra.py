"""Idempotent PostgreSQL 16 benchmark seeder for Phase 11 real-infrastructure runs.

Refuses SQLite or memory:// Redis. Creates a dedicated local benchmark user, seeds
N realistic URLs (default 100,000) + 50 expired URLs + scoped API keys, and writes:
  - benchmark_reports/real_infra_phase11/data/codes.json (short codes only, zero secrets)
  - benchmark_reports/real_infra_phase11/data/bench_env.sh (chmod 600, ephemeral local creds)
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import string
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import func, insert, select

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
DATA_DIR = Path(__file__).resolve().parent / "data"
ALPHABET = string.ascii_letters + string.digits


def _require_real_pg() -> tuple[str, str]:
    db_url = os.environ.get("DATABASE_URL", "")
    api_url = os.environ.get("TARGET_API_URL", "http://127.0.0.1:8000").rstrip("/")
    if not db_url.startswith("postgresql+asyncpg://"):
        raise SystemExit("BLOCKED: DATABASE_URL must start with postgresql+asyncpg:// (no SQLite allowed).")
    return db_url, api_url


def _gen_codes(count: int, length: int = 7) -> list[str]:
    rng = secrets.SystemRandom()
    seen: set[str] = set()
    while len(seen) < count:
        seen.add("".join(rng.choice(ALPHABET) for _ in range(length)))
    return list(seen)


async def main() -> None:
    _db_url, api_url = _require_real_pg()
    n_links = int(os.environ.get("SEED_LINK_COUNT", "100000"))
    if n_links < 5000 or n_links > 1_000_000:
        raise SystemExit("SEED_LINK_COUNT must be between 5000 and 1000000.")

    sys.path.insert(0, str(BACKEND_DIR))
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models import Link, User

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    email = os.environ.get("BENCH_USER_EMAIL", "phase11-bench@example.local")
    password = os.environ.get("BENCH_USER_PASSWORD") or f"P11!{secrets.token_hex(12)}"

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(
                email=email,
                hashed_password=hash_password(password),
                is_active=True,
                role="admin",
                is_verified=True,
                max_links=max(200_000, n_links + 100_000),
                api_quota_per_minute=100_000,
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)
        existing = int(
            (await db.execute(select(func.count(Link.id)).where(Link.owner_id == user.id))).scalar_one() or 0
        )
        if existing < n_links:
            to_add = n_links - existing
            codes = _gen_codes(to_add)
            chunk_size = 5000
            for start in range(0, len(codes), chunk_size):
                chunk = codes[start : start + chunk_size]
                rows = [
                    {
                        "owner_id": user.id,
                        "short_code": c,
                        "original_url": f"https://example.com/p11/{start + i}",
                        "expires_at": None,
                        "clicks": 0,
                        "is_active": True,
                    }
                    for i, c in enumerate(chunk)
                ]
                await db.execute(insert(Link.__table__), rows)
                await db.commit()
            print(f"Seeded {to_add} new links (total now >= {n_links}).", flush=True)

        # Ensure 50 expired links exist for edge-case 410 testing
        exp_existing = int(
            (
                await db.execute(
                    select(func.count(Link.id)).where(Link.owner_id == user.id, Link.expires_at.is_not(None))
                )
            ).scalar_one()
            or 0
        )
        if exp_existing < 50:
            past = datetime.now(UTC) - timedelta(days=2)
            exp_rows = [
                {
                    "owner_id": user.id,
                    "short_code": f"p11exp{i:02d}",
                    "original_url": f"https://example.com/p11/exp/{i}",
                    "expires_at": past,
                    "clicks": 0,
                    "is_active": True,
                }
                for i in range(exp_existing, 50)
            ]
            await db.execute(insert(Link.__table__), exp_rows)
            await db.commit()

        hot_rows = (
            await db.execute(
                select(Link.short_code)
                .where(Link.owner_id == user.id, Link.expires_at.is_(None))
                .order_by(Link.id.asc())
                .limit(1000)
            )
        ).scalars().all()
        cold_rows = (
            await db.execute(
                select(Link.short_code)
                .where(Link.owner_id == user.id, Link.expires_at.is_(None))
                .order_by(Link.id.desc())
                .limit(5000)
            )
        ).scalars().all()
        exp_codes = (
            await db.execute(
                select(Link.short_code)
                .where(Link.owner_id == user.id, Link.expires_at.is_not(None))
                .limit(50)
            )
        ).scalars().all()

    codes_path = DATA_DIR / "codes.json"
    codes_path.write_text(
        json.dumps(
            {
                "expected_location_prefix": "https://example.com/p11/",
                "hot_codes": list(hot_rows),
                "less_frequent_codes": list(cold_rows),
                "expired_codes": list(exp_codes),
            }
        ),
        encoding="utf-8",
    )

    # Mint ephemeral local JWT + scoped API keys (never printed to stdout!)
    async with httpx.AsyncClient(base_url=api_url, timeout=15.0) as cl:
        lr = await cl.post("/api/auth/login", data={"username": email, "password": password})
        lr.raise_for_status()
        token = lr.json()["access_token"]
        hdrs = {"Authorization": f"Bearer {token}"}
        kr = await cl.post(
            "/api/auth/api-keys",
            json={"name": "p11-read", "scopes": ["links:read"], "rate_limit_per_minute": 10000},
            headers=hdrs,
        )
        kw = await cl.post(
            "/api/auth/api-keys",
            json={"name": "p11-write", "scopes": ["links:write"], "rate_limit_per_minute": 10000},
            headers=hdrs,
        )
        kl = await cl.post(
            "/api/auth/api-keys",
            json={"name": "p11-lim", "scopes": ["links:read"], "rate_limit_per_minute": 100},
            headers=hdrs,
        )
        kr.raise_for_status()
        kw.raise_for_status()
        kl.raise_for_status()

    env_path = DATA_DIR / "bench_env.sh"
    env_path.write_text(
        "\n".join(
            [
                f"export TEST_USER_BEARER_TOKEN='{token}'",
                f"export TEST_API_KEY_READ='{kr.json()['api_key']}'",
                f"export TEST_API_KEY_WRITE='{kw.json()['api_key']}'",
                f"export TEST_API_KEY_LIMITED='{kl.json()['api_key']}'",
                "",
            ]
        ),
        encoding="utf-8",
    )
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    print(f"Wrote {codes_path} ({len(hot_rows)} hot, {len(cold_rows)} cold, {len(exp_codes)} expired).")
    print(f"Wrote ephemeral local credentials to {env_path} (mode 0600, zero secrets printed).")


if __name__ == "__main__":
    asyncio.run(main())
