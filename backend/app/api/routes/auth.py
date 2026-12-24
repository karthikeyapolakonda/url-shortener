from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from ...core.config import settings
from ...core.exceptions import (
    DuplicateUserError,
    InvalidCredentialsError,
    ResourceNotFoundError,
    TokenRevokedError,
)
from ...middleware.rate_limiter import rate_limiter
from ...models import User
from ...schemas import (
    APIKeyCreate,
    APIKeyCreatedOut,
    APIKeyOut,
    EmailVerifyConfirm,
    LogoutRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    RefreshRequest,
    Token,
    UserCreate,
    UserOut,
)
from ...services.auth_service import AuthService
from ..dependencies import get_auth_service, get_current_user
from ..dependencies.auth import require_bearer_jwt

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=Token, status_code=status.HTTP_201_CREATED)
async def register_user(
    payload: UserCreate,
    request: Request,
    service: AuthService = Depends(get_auth_service),
) -> Token:
    await rate_limiter.check("register", request)
    try:
        return await service.register(payload, request_id=getattr(request.state, "request_id", None))
    except DuplicateUserError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/login", response_model=Token)
async def login_user(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    service: AuthService = Depends(get_auth_service),
) -> Token:
    await rate_limiter.check("login", request)
    try:
        return await service.login(
            form_data.username,
            form_data.password,
            request_id=getattr(request.state, "request_id", None),
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


@router.post("/refresh", response_model=Token)
async def refresh_tokens(
    payload: RefreshRequest,
    request: Request,
    service: AuthService = Depends(get_auth_service),
) -> Token:
    await rate_limiter.check("login", request)
    try:
        return await service.refresh(payload.refresh_token)
    except (InvalidCredentialsError, TokenRevokedError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout_user(
    payload: LogoutRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> None:
    await service.logout(
        access_jti=getattr(request.state, "access_jti", None),
        refresh_token=payload.refresh_token,
        user_id=current_user.id,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/password-reset/request")
async def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    await rate_limiter.check("login", request)
    raw = await service.request_password_reset(payload.email)
    out: dict[str, Any] = {"message": "If an account exists for that email, a reset link has been issued."}
    if settings.expose_dev_tokens and raw:
        out["dev_token"] = raw
    return out


@router.post("/password-reset/confirm")
async def confirm_password_reset(
    payload: PasswordResetConfirm,
    request: Request,
    service: AuthService = Depends(get_auth_service),
) -> dict[str, str]:
    await rate_limiter.check("login", request)
    try:
        await service.confirm_password_reset(payload.token, payload.new_password)
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"message": "Password updated successfully"}


@router.post("/verify-email/request")
async def request_email_verification(
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    require_bearer_jwt(request)
    raw = await service.request_email_verification(current_user)
    out: dict[str, Any] = {"message": "Verification token issued."}
    if settings.expose_dev_tokens:
        out["dev_token"] = raw
    return out


@router.post("/verify-email/confirm")
async def confirm_email_verification(
    payload: EmailVerifyConfirm,
    request: Request,
    service: AuthService = Depends(get_auth_service),
) -> dict[str, str]:
    await rate_limiter.check("login", request)
    try:
        await service.confirm_email_verification(payload.token)
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"message": "Email verified successfully"}


@router.get("/me", response_model=UserOut)
async def read_current_user(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.post("/api-keys", response_model=APIKeyCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: APIKeyCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> APIKeyCreatedOut:
    require_bearer_jwt(request)
    return await service.create_api_key(current_user, payload)


@router.get("/api-keys", response_model=list[APIKeyOut])
async def list_api_keys(
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> list[APIKeyOut]:
    require_bearer_jwt(request)
    return await service.list_api_keys(current_user)


@router.post("/api-keys/{key_id}/rotate", response_model=APIKeyCreatedOut)
async def rotate_api_key(
    key_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> APIKeyCreatedOut:
    require_bearer_jwt(request)
    try:
        return await service.rotate_api_key(current_user, key_id)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> None:
    require_bearer_jwt(request)
    try:
        await service.revoke_api_key(current_user, key_id)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
