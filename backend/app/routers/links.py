from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from .. import crud, models, schemas
from ..config import settings
from ..database import get_db
from ..dependencies import get_current_user
from ..services.cache import cache_link, invalidate_link_cache
from ..services.rate_limit import rate_limiter

router = APIRouter(prefix="/api/links", tags=["links"])


def _to_out(link: models.Link) -> schemas.LinkOut:
    return schemas.LinkOut(
        short_code=link.short_code,
        short_url=f"{settings.base_url.rstrip('/')}/{link.short_code}",
        original_url=link.original_url,
        created_at=link.created_at,
        expires_at=link.expires_at,
        clicks=link.clicks,
        is_active=link.is_active,
    )


@router.post("", response_model=schemas.LinkOut, status_code=status.HTTP_201_CREATED)
async def shorten_url(
    payload: schemas.LinkCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
) -> schemas.LinkOut:
    """Create a new short link. Provide custom_code for a vanity alias,
    otherwise one is generated. expires_in_days makes the link auto-expire."""
    await rate_limiter.check("create_link", request, subject=f"user:{current_user.id}")
    try:
        link = await crud.create_link(db, payload, current_user)
    except crud.DuplicateShortCodeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except crud.ShortCodeGenerationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    await cache_link(link)
    return _to_out(link)


@router.get("", response_model=schemas.LinkListOut)
async def get_links(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
) -> schemas.LinkListOut:
    """Paginated list of the current user's links, most recent first."""
    total, items = await crud.list_links(db, current_user.id, skip, limit)
    return schemas.LinkListOut(total=total, items=[_to_out(i) for i in items])


@router.get("/{short_code}", response_model=schemas.LinkOut)
async def get_link_stats(
    short_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
) -> schemas.LinkOut:
    """Look up a link's metadata and click count without following the redirect."""
    link = await crud.get_owned_link_by_code(db, current_user.id, short_code)
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short link not found")
    return _to_out(link)


@router.delete("/{short_code}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_link(
    short_code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
) -> None:
    await rate_limiter.check("delete_link", request, subject=f"user:{current_user.id}")
    link = await crud.get_owned_link_by_code(db, current_user.id, short_code)
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short link not found")
    await crud.delete_link(db, link)
    await invalidate_link_cache(short_code)
