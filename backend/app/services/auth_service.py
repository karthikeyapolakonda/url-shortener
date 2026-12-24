"""Authentication, refresh-token rotation, revocation, password reset, email verification, & API keys."""

from __future__ import annotations

import secrets
from datetime import timedelta

from sqlalchemy.exc import IntegrityError

from ..cache import RedisUnavailableError, cache_user, invalidate_user_cache, redis_cache_gateway
from ..core.config import settings
from ..core.exceptions import (
    DuplicateUserError,
    InvalidCredentialsError,
    ResourceNotFoundError,
    TokenRevokedError,
)
from ..core.security import (
    create_access_token,
    create_refresh_token,
    decode_token_claims,
    generate_api_key,
    generate_opaque_token,
    hash_password_async,
    hash_token,
    verify_password_async,
)
from ..models import User
from ..monitoring.metrics import SECURITY_EVENTS_TOTAL
from ..repositories.url_repository import URLRepository
from ..schemas import APIKeyCreate, APIKeyCreatedOut, APIKeyOut, Token, UserCreate, UserOut
from ..utils.short_code import as_utc, utc_now

_REVOKED_PREFIX = "auth:v1:revoked_jti:"


async def revoke_access_jti(jti: str, ttl_seconds: int | None = None) -> None:
    if not jti or not settings.redis_enabled:
        return
    ttl = ttl_seconds or (settings.access_token_expire_minutes * 60)
    try:
        await redis_cache_gateway.set(f"{_REVOKED_PREFIX}{jti}", "1", max(60, ttl))
    except RedisUnavailableError:
        return


async def is_access_jti_revoked(jti: str) -> bool:
    if not jti or not settings.redis_enabled:
        return False
    try:
        return await redis_cache_gateway.exists(f"{_REVOKED_PREFIX}{jti}")
    except RedisUnavailableError:
        return False


class AuthService:
    def __init__(self, repo: URLRepository) -> None:
        self.repo = repo

    async def _issue_token_pair(self, user: User) -> Token:
        access_token, expires_in, _jti = create_access_token(
            user.email,
            user_id=user.id,
            role=getattr(user, "role", "user") or "user",
        )
        refresh_token, r_jti, _r_exp_s, r_exp_at = create_refresh_token(user.email, user_id=user.id)
        await self.repo.create_refresh_token(
            user_id=user.id,
            jti=r_jti,
            token_hash=hash_token(refresh_token),
            expires_at=r_exp_at,  # type: ignore[arg-type]
        )
        return Token(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=expires_in,
            user=UserOut.model_validate(user),
        )

    async def register(self, payload: UserCreate, *, request_id: str | None = None) -> Token:
        existing = await self.repo.get_user_by_email(payload.email)
        if existing is not None:
            raise DuplicateUserError("An account with this email already exists")

        hashed = await hash_password_async(payload.password)
        try:
            user = await self.repo.create_user(email=payload.email, hashed_password=hashed)
        except IntegrityError as exc:
            await self.repo.db.rollback()
            raise DuplicateUserError("An account with this email already exists") from exc

        await self.repo.write_audit_log(
            actor_user_id=user.id,
            action="auth.register",
            resource_type="user",
            resource_id=str(user.id),
            request_id=request_id,
        )
        cache_user(user)
        return await self._issue_token_pair(user)

    async def login(self, email: str, password: str, *, request_id: str | None = None) -> Token:
        user = await self.repo.get_user_by_email(email)
        if user is None or not await verify_password_async(password, user.hashed_password):
            SECURITY_EVENTS_TOTAL.labels("login_failed").inc()
            raise InvalidCredentialsError("Incorrect email or password")
        if not user.is_active:
            raise InvalidCredentialsError("Account is inactive")

        await self.repo.write_audit_log(
            actor_user_id=user.id,
            action="auth.login",
            resource_type="user",
            resource_id=str(user.id),
            request_id=request_id,
        )
        cache_user(user)
        return await self._issue_token_pair(user)

    async def refresh(self, refresh_token: str) -> Token:
        claims = decode_token_claims(refresh_token, expected_type="refresh")
        if claims is None:
            raise InvalidCredentialsError("Invalid refresh token")
        jti = str(claims.get("jti", ""))
        row = await self.repo.get_refresh_token_by_jti(jti)
        if row is None:
            raise InvalidCredentialsError("Invalid refresh token")
        if row.revoked_at is not None:
            # Refresh-token reuse detected: revoke ALL active refresh tokens for this user
            SECURITY_EVENTS_TOTAL.labels("refresh_reuse").inc()
            await self.repo.revoke_all_user_refresh_tokens(row.user_id)
            raise TokenRevokedError("Refresh token has been revoked")
        if as_utc(row.expires_at) <= utc_now():
            raise InvalidCredentialsError("Refresh token has expired")
        if not secrets.compare_digest(row.token_hash, hash_token(refresh_token)):
            raise InvalidCredentialsError("Invalid refresh token")

        user = await self.repo.get_user_by_id(row.user_id)
        if user is None or not user.is_active:
            raise InvalidCredentialsError("Account is inactive")

        # Atomic conditional rotation prevents concurrent double-issuance (TOCTOU safe)
        if not await self.repo.revoke_refresh_token(jti, owner_user_id=row.user_id):
            SECURITY_EVENTS_TOTAL.labels("refresh_reuse").inc()
            await self.repo.revoke_all_user_refresh_tokens(row.user_id)
            raise TokenRevokedError("Refresh token has been revoked")
        cache_user(user)
        return await self._issue_token_pair(user)

    async def logout(
        self,
        *,
        access_jti: str | None,
        refresh_token: str | None,
        user_id: int,
        request_id: str | None = None,
    ) -> None:
        if access_jti:
            await revoke_access_jti(access_jti)
        if refresh_token:
            claims = decode_token_claims(refresh_token, expected_type="refresh")
            if claims and claims.get("jti"):
                # Enforce ownership so a user cannot revoke another user's refresh token
                await self.repo.revoke_refresh_token(str(claims["jti"]), owner_user_id=user_id)
        await self.repo.write_audit_log(
            actor_user_id=user_id,
            action="auth.logout",
            resource_type="user",
            resource_id=str(user_id),
            request_id=request_id,
        )

    async def request_password_reset(self, email: str) -> str | None:
        user = await self.repo.get_user_by_email(email)
        if user is None:
            return None
        raw = generate_opaque_token(32)
        expires_at = utc_now() + timedelta(minutes=settings.password_reset_expire_minutes)
        await self.repo.create_password_reset_token(user_id=user.id, token_hash=hash_token(raw), expires_at=expires_at)
        return raw

    async def confirm_password_reset(self, token: str, new_password: str) -> None:
        row = await self.repo.get_password_reset_token(hash_token(token))
        if row is None or row.used_at is not None or as_utc(row.expires_at) <= utc_now():
            raise InvalidCredentialsError("Invalid or expired password reset token")
        user = await self.repo.get_user_by_id(row.user_id)
        if user is None:
            raise InvalidCredentialsError("Invalid password reset token")
        if not await self.repo.mark_password_reset_used(row.id):
            raise InvalidCredentialsError("Invalid or expired password reset token")
        new_hash = await hash_password_async(new_password)
        await self.repo.set_user_password(user.id, new_hash)
        await self.repo.revoke_all_user_refresh_tokens(user.id)
        invalidate_user_cache(user.email)

    async def request_email_verification(self, user: User) -> str:
        raw = generate_opaque_token(32)
        expires_at = utc_now() + timedelta(hours=settings.email_verification_expire_hours)
        await self.repo.create_email_verification_token(
            user_id=user.id,
            token_hash=hash_token(raw),
            expires_at=expires_at,
        )
        return raw

    async def confirm_email_verification(self, token: str) -> None:
        row = await self.repo.get_email_verification_token(hash_token(token))
        if row is None or row.used_at is not None or as_utc(row.expires_at) <= utc_now():
            raise InvalidCredentialsError("Invalid or expired verification token")
        user = await self.repo.get_user_by_id(row.user_id)
        if user is None:
            raise InvalidCredentialsError("Invalid verification token")
        if not await self.repo.mark_email_verification_used(row.id):
            raise InvalidCredentialsError("Invalid or expired verification token")
        await self.repo.mark_user_verified(user.id)
        invalidate_user_cache(user.email)

    async def create_api_key(self, user: User, payload: APIKeyCreate) -> APIKeyCreatedOut:
        raw_key, prefix, key_hash = generate_api_key()
        expires_at = utc_now() + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
        ak = await self.repo.create_api_key(
            user_id=user.id,
            name=payload.name,
            key_prefix=prefix,
            key_hash=key_hash,
            scopes=",".join(payload.scopes),
            rate_limit_per_minute=payload.rate_limit_per_minute,
            expires_at=expires_at,
        )
        return APIKeyCreatedOut(
            **APIKeyOut.model_validate(ak).model_dump(),
            api_key=raw_key,
        )

    async def list_api_keys(self, user: User) -> list[APIKeyOut]:
        return [APIKeyOut.model_validate(k) for k in await self.repo.list_api_keys(user.id)]

    async def revoke_api_key(self, user: User, key_id: int) -> None:
        ak = await self.repo.get_owned_api_key(user.id, key_id)
        if ak is None:
            raise ResourceNotFoundError("API key not found")
        await self.repo.revoke_api_key(key_id, owner_user_id=user.id)

    async def rotate_api_key(self, user: User, key_id: int) -> APIKeyCreatedOut:
        ak = await self.repo.get_owned_api_key(user.id, key_id)
        if ak is None or ak.revoked_at is not None:
            raise ResourceNotFoundError("Active API key not found")
        if not await self.repo.revoke_api_key(key_id, owner_user_id=user.id):
            raise ResourceNotFoundError("Active API key not found")
        raw_key, prefix, key_hash = generate_api_key()
        new_ak = await self.repo.create_api_key(
            user_id=user.id,
            name=ak.name,
            key_prefix=prefix,
            key_hash=key_hash,
            scopes=ak.scopes,
            rate_limit_per_minute=ak.rate_limit_per_minute,
            expires_at=ak.expires_at,
        )
        return APIKeyCreatedOut(**APIKeyOut.model_validate(new_ak).model_dump(), api_key=raw_key)
