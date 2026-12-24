"""Custom domains router with tenant isolation and TXT-token ownership verification."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError

from ...middleware.rate_limiter import rate_limiter
from ...models import User
from ...repositories.url_repository import URLRepository
from ...schemas import CustomDomainCreate, CustomDomainOut
from ..dependencies import get_current_user, get_repository

router = APIRouter(prefix="/domains", tags=["domains"])


@router.post("", response_model=CustomDomainOut, status_code=status.HTTP_201_CREATED)
async def register_custom_domain(
    payload: CustomDomainCreate,
    current_user: User = Depends(get_current_user),
    repo: URLRepository = Depends(get_repository),
) -> CustomDomainOut:
    token = f"stub-verify={secrets.token_urlsafe(24)}"
    try:
        dom = await repo.create_custom_domain(
            owner_id=current_user.id,
            domain=payload.domain,
            verification_token=token,
        )
    except IntegrityError as exc:
        await repo.db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Domain is already registered") from exc
    return CustomDomainOut.model_validate(dom)


@router.get("", response_model=list[CustomDomainOut])
async def list_custom_domains(
    current_user: User = Depends(get_current_user),
    repo: URLRepository = Depends(get_repository),
) -> list[CustomDomainOut]:
    return [CustomDomainOut.model_validate(d) for d in await repo.list_custom_domains(current_user.id)]


@router.post("/{domain_id}/verify", response_model=CustomDomainOut)
async def verify_custom_domain(
    domain_id: int,
    token: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    repo: URLRepository = Depends(get_repository),
) -> CustomDomainOut:
    """Confirm ownership token (in production, pair with DNS TXT lookup `_stub-verify.<domain>`)."""
    await rate_limiter.check("login", request, subject=f"user:{current_user.id}:domain_verify")
    dom = await repo.get_owned_custom_domain(current_user.id, domain_id)
    if dom is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found")
    if not secrets.compare_digest(token, dom.verification_token):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Verification token mismatch")
    updated = await repo.mark_domain_verified(dom.id)
    return CustomDomainOut.model_validate(updated)


@router.delete("/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_custom_domain(
    domain_id: int,
    current_user: User = Depends(get_current_user),
    repo: URLRepository = Depends(get_repository),
) -> None:
    dom = await repo.get_owned_custom_domain(current_user.id, domain_id)
    if dom is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found")
    await repo.delete_custom_domain(dom)
