import re

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status

from ...core.exceptions import (
    BlockedUrlError,
    ConflictError,
    DuplicateShortCodeError,
    QuotaExceededError,
    ResourceNotFoundError,
    ShortCodeGenerationError,
)
from ...middleware.rate_limiter import rate_limiter
from ...models import User
from ...schemas import (
    LinkBulkCreate,
    LinkBulkCreateOut,
    LinkBulkDelete,
    LinkBulkDeleteOut,
    LinkCreate,
    LinkListOut,
    LinkOut,
    LinkUpdate,
)
from ...services.qr_service import render_qr_code
from ...services.url_service import URLService
from ..dependencies import get_current_user, get_url_read_service, get_url_service
from ..dependencies.auth import enforce_api_key_scope

router = APIRouter(prefix="/links", tags=["links"])


@router.post("", response_model=LinkOut, status_code=status.HTTP_201_CREATED)
async def shorten_url(
    payload: LinkCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_service),
) -> LinkOut:
    enforce_api_key_scope(request, "links:write")
    await rate_limiter.check("create_link", request, subject=f"user:{current_user.id}")
    try:
        return await service.create_link(payload, current_user, idempotency_key=idempotency_key)
    except DuplicateShortCodeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except BlockedUrlError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ShortCodeGenerationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.post("/bulk", response_model=LinkBulkCreateOut, status_code=status.HTTP_201_CREATED)
async def bulk_shorten_urls(
    payload: LinkBulkCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_service),
) -> LinkBulkCreateOut:
    enforce_api_key_scope(request, "links:write")
    await rate_limiter.check("create_link", request, subject=f"user:{current_user.id}")
    try:
        return await service.bulk_create_links(payload, current_user)
    except DuplicateShortCodeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except BlockedUrlError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/bulk", response_model=LinkBulkDeleteOut)
async def bulk_delete_urls(
    payload: LinkBulkDelete,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_service),
) -> LinkBulkDeleteOut:
    enforce_api_key_scope(request, "links:write")
    await rate_limiter.check("delete_link", request, subject=f"user:{current_user.id}")
    return await service.bulk_delete_links(current_user.id, payload.short_codes)


@router.get("", response_model=LinkListOut)
async def get_links(
    request: Request,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = Query(None, description="Opaque keyset cursor for O(log N) deep pagination"),
    include_total: bool = Query(True, description="Set false to skip COUNT(*) on large datasets"),
    q: str | None = Query(None, max_length=120, description="Search by code, URL, or title"),
    is_active: bool | None = Query(None),
    tag: str | None = Query(None, max_length=64),
    expired: bool | None = Query(None),
    sort_by: str = Query("created_at", pattern="^(created_at|clicks|short_code)$"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_read_service),
) -> LinkListOut:
    enforce_api_key_scope(request, "links:read")
    try:
        return await service.list_links(
            current_user.id,
            skip=skip,
            limit=limit,
            cursor=cursor,
            include_total=include_total,
            q=q,
            is_active=is_active,
            tag=tag,
            expired=expired,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("/{short_code}", response_model=LinkOut)
async def get_link_stats(
    short_code: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_read_service),
) -> LinkOut:
    enforce_api_key_scope(request, "links:read")
    try:
        return await service.get_link_stats(current_user.id, short_code)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{short_code}/qr")
async def get_link_qr(
    short_code: str,
    request: Request,
    format: str = Query("svg", pattern="^(svg|png)$"),
    size: int = Query(256, ge=64, le=1024),
    download: bool = Query(False),
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_read_service),
) -> Response:
    enforce_api_key_scope(request, "links:read")
    try:
        link = await service.get_link_stats(current_user.id, short_code)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    data, media_type = render_qr_code(link.short_url, fmt=format, size=size)
    headers = {"Cache-Control": "public, max-age=86400"}
    if download:
        safe_name = re.sub(r"[^A-Za-z0-9_-]", "", short_code) or "qr"
        headers["Content-Disposition"] = f'attachment; filename="{safe_name}.{format}"'
    return Response(content=data, media_type=media_type, headers=headers)


@router.patch("/{short_code}", response_model=LinkOut)
async def update_link(
    short_code: str,
    payload: LinkUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_service),
) -> LinkOut:
    enforce_api_key_scope(request, "links:write")
    await rate_limiter.check("update_link", request, subject=f"user:{current_user.id}")
    try:
        return await service.update_link(current_user.id, short_code, payload)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except BlockedUrlError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.delete("/{short_code}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_link(
    short_code: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    service: URLService = Depends(get_url_service),
) -> None:
    enforce_api_key_scope(request, "links:write")
    await rate_limiter.check("delete_link", request, subject=f"user:{current_user.id}")
    try:
        await service.delete_link(current_user.id, short_code)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
