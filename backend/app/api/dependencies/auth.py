from datetime import datetime

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer

from ...cache import cache_user, get_cached_user
from ...core.config import settings
from ...core.security import decode_token_claims, hash_token
from ...db.session import AsyncSessionLocal
from ...models import User
from ...repositories.url_repository import URLRepository
from ...services.auth_service import is_access_jti_revoked
from ...utils.short_code import as_utc, utc_now

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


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
    # Support X-API-Key authentication alongside Bearer JWT
    api_key = request.headers.get("x-api-key")
    if not token and api_key:
        async with AsyncSessionLocal() as db:
            repo = URLRepository(db)
            joined = await repo.get_api_key_with_user_by_hash(hash_token(api_key))
            if joined is None:
                raise _unauth()
            key_row, user = joined
            now = utc_now()
            if key_row.revoked_at is not None:
                raise _unauth()
            if key_row.expires_at is not None and as_utc(key_row.expires_at) <= now:
                raise _unauth()
            if user is None or not user.is_active:
                raise _unauth()
            touch_interval = settings.api_key_touch_interval_seconds
            should_touch = key_row.last_used_at is None or (
                touch_interval == 0 or (now - as_utc(key_row.last_used_at)).total_seconds() >= touch_interval
            )
            if should_touch:
                await repo.touch_api_key(key_row.id)
        request.state.user_id = user.id
        request.state.auth_method = "api_key"
        request.state.api_key_scopes = set(key_row.scopes.split(",")) if key_row.scopes else set()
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
