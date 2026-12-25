from datetime import datetime
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import bindparam, select, update

from ...cache import RedisUnavailableError, cache_user, get_cached_user, redis_cache_gateway
from ...core.config import settings
from ...core.security import decode_token_claims, hash_token
from ...db.session import AsyncSessionLocal, engine, read_engine
from ...models import APIKey, User
from ...monitoring.metrics import RATE_LIMIT_DECISIONS_TOTAL
from ...repositories.url_repository import URLRepository
from ...services.auth_service import is_access_jti_revoked
from ...utils.short_code import as_utc, utc_now

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

_API_KEY_LOOKUP_STMT: Any = None
_API_KEY_TOUCH_STMT: Any = None


def _get_api_key_stmts() -> tuple[Any, Any]:
    global _API_KEY_LOOKUP_STMT, _API_KEY_TOUCH_STMT
    if _API_KEY_LOOKUP_STMT is None:
        ak = APIKey.__table__
        u = User.__table__
        _API_KEY_LOOKUP_STMT = (
            select(
                ak.c.id,
                ak.c.revoked_at,
                ak.c.expires_at,
                ak.c.last_used_at,
                ak.c.rate_limit_per_minute,
                ak.c.scopes,
                u.c.id,
                u.c.email,
                u.c.is_active,
                u.c.role,
                u.c.is_verified,
                u.c.max_links,
                u.c.api_quota_per_minute,
                u.c.created_at,
            )
            .select_from(ak.join(u, ak.c.user_id == u.c.id))
            .where(ak.c.key_hash == bindparam("b_hash"))
        )
        _API_KEY_TOUCH_STMT = (
            update(ak).where(ak.c.id == bindparam("b_id")).values(last_used_at=bindparam("b_now"))
        )
    return _API_KEY_LOOKUP_STMT, _API_KEY_TOUCH_STMT


def _unauth() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
) -> User:
    # Support X-API-Key authentication alongside Bearer JWT (compiled Core JOIN preserves instant revocation)
    api_key = request.headers.get("x-api-key")
    if not token and api_key:
        lookup_stmt, touch_stmt = _get_api_key_stmts()
        async with read_engine.connect() as conn:
            row = (await conn.execute(lookup_stmt, {"b_hash": hash_token(api_key)})).one_or_none()
        if row is None:
            raise _unauth()
        (
            key_id,
            revoked_at,
            expires_at,
            last_used_at,
            rate_limit_per_minute,
            scopes_raw,
            user_id,
            email,
            is_active,
            role,
            is_verified,
            max_links,
            api_quota_per_minute,
            created_at,
        ) = row
        now = utc_now()
        if revoked_at is not None:
            raise _unauth()
        if expires_at is not None and as_utc(expires_at) <= now:
            raise _unauth()
        if not is_active:
            raise _unauth()
        touch_interval = settings.api_key_touch_interval_seconds
        should_touch = last_used_at is None or (
            touch_interval == 0 or (now - as_utc(last_used_at)).total_seconds() >= touch_interval
        )
        if should_touch:
            async with engine.begin() as write_conn:
                await write_conn.execute(touch_stmt, {"b_id": key_id, "b_now": now})
        if settings.rate_limit_enabled and settings.redis_enabled:
            rl_key = f"rate:v1:apikey:{key_id}"
            try:
                count, retry_after = await redis_cache_gateway.increment(rl_key, 60)
            except (RedisUnavailableError, Exception):
                RATE_LIMIT_DECISIONS_TOTAL.labels("api_key", "fail_open").inc()
            else:
                if count > int(rate_limit_per_minute):
                    RATE_LIMIT_DECISIONS_TOTAL.labels("api_key", "rejected").inc()
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="API key rate limit exceeded",
                        headers={"Retry-After": str(max(1, retry_after))},
                    )
                RATE_LIMIT_DECISIONS_TOTAL.labels("api_key", "allowed").inc()
        user = User(
            id=int(user_id),
            email=str(email),
            hashed_password="",
            is_active=bool(is_active),
            role=str(role or "user"),
            is_verified=bool(is_verified),
            max_links=int(max_links),
            api_quota_per_minute=int(api_quota_per_minute),
            created_at=created_at,
        )
        request.state.user_id = user.id
        request.state.auth_method = "api_key"
        request.state.api_key_scopes = {s.strip() for s in (scopes_raw or "").split(",") if s.strip()}
        return user

    if not token:
        raise _unauth()

    claims = decode_token_claims(token, expected_type="access")
    if claims is None:
        raise _unauth()
    jti = str(claims.get("jti", ""))
    if jti and await is_access_jti_revoked(jti):
        raise _unauth()
    request.state.access_jti = jti
    subject = str(claims["sub"])

    cached = get_cached_user(subject)
    if cached is not None:
        if not cached.is_active:
            raise _unauth()
        request.state.user_id = cached.id
        return User(
            id=cached.id,
            email=cached.email,
            hashed_password="",
            is_active=cached.is_active,
            role=cached.role,
            is_verified=cached.is_verified,
            max_links=cached.max_links,
            api_quota_per_minute=cached.api_quota_per_minute,
            created_at=datetime.fromisoformat(cached.created_at_iso),
        )

    async with AsyncSessionLocal() as db:
        user = await URLRepository(db).get_user_by_email(subject)

    if user is None or not user.is_active:
        raise _unauth()

    cache_user(user)
    request.state.user_id = user.id
    return user


async def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if (getattr(current_user, "role", "user") or "user") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator privileges required")
    return current_user


def enforce_api_key_scope(request: Request, required_scope: str) -> None:
    """Enforce scope on X-API-Key callers while leaving Bearer JWT full-access unchanged."""
    if getattr(request.state, "auth_method", None) != "api_key":
        return
    scopes: set[str] = getattr(request.state, "api_key_scopes", set())
    if required_scope not in scopes and "*" not in scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"API key is missing required scope '{required_scope}'",
        )


def require_bearer_jwt(request: Request) -> None:
    """Prevent API keys from escalating privileges via key/account management endpoints."""
    if getattr(request.state, "auth_method", None) == "api_key":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bearer JWT authentication is required for this endpoint",
        )
