import hashlib
import secrets
from datetime import timedelta
from uuid import uuid4

import anyio
import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash

from ..utils.short_code import utc_now
from .config import settings

password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash)


async def hash_password_async(password: str) -> str:
    """Offload CPU-heavy Argon2id hashing off the asyncio event loop."""
    return await anyio.to_thread.run_sync(password_hasher.hash, password)


async def verify_password_async(password: str, password_hash: str) -> bool:
    """Offload CPU-heavy Argon2id verification off the asyncio event loop."""
    return await anyio.to_thread.run_sync(password_hasher.verify, password, password_hash)


def hash_token(raw_token: str) -> str:
    """SHA-256 hex digest for storing API keys, refresh/reset/verification tokens."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    return secrets.compare_digest(hash_token(raw_token), expected_hash)


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def generate_api_key() -> tuple[str, str, str]:
    """Return (raw_key, key_prefix, key_hash). Raw key is shown ONCE at creation."""
    prefix = f"stb_{secrets.token_hex(4)}"
    secret_part = secrets.token_urlsafe(24)
    raw_key = f"{prefix}_{secret_part}"
    return raw_key, prefix, hash_token(raw_key)


def create_access_token(
    subject: str,
    user_id: int | None = None,
    role: str = "user",
    jti: str | None = None,
) -> tuple[str, int, str]:
    now = utc_now()
    expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    expires_at = now + expires_delta
    token_jti = jti or uuid4().hex
    payload: dict[str, object] = {
        "sub": subject,
        "typ": "access",
        "jti": token_jti,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    if user_id is not None:
        payload["uid"] = user_id
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, int(expires_delta.total_seconds()), token_jti


def create_refresh_token(subject: str, user_id: int) -> tuple[str, str, int, object]:
    now = utc_now()
    expires_delta = timedelta(days=settings.refresh_token_expire_days)
    expires_at = now + expires_delta
    token_jti = uuid4().hex
    payload: dict[str, object] = {
        "sub": subject,
        "uid": user_id,
        "typ": "refresh",
        "jti": token_jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, token_jti, int(expires_delta.total_seconds()), expires_at


def decode_token_claims(token: str, *, expected_type: str = "access") -> dict[str, object] | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except InvalidTokenError:
        return None
    tok_type = payload.get("typ", "access")
    if tok_type != expected_type:
        return None
    if not isinstance(payload.get("sub"), str):
        return None
    return payload


def decode_access_token(token: str) -> str | None:
    claims = decode_token_claims(token, expected_type="access")
    return str(claims["sub"]) if claims else None
