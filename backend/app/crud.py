from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from . import models, schemas, utils
from .config import settings


class DuplicateShortCodeError(ValueError):
    pass


class ShortCodeGenerationError(RuntimeError):
    pass


async def get_user_by_email(db: AsyncSession, email: str) -> models.User | None:
    result = await db.execute(select(models.User).where(models.User.email == email.lower()))
    return result.scalar_one_or_none()


async def create_user(db: AsyncSession, *, email: str, hashed_password: str) -> models.User:
    user = models.User(email=email.lower(), hashed_password=hashed_password)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def get_link_by_code(db: AsyncSession, short_code: str) -> models.Link | None:
    result = await db.execute(select(models.Link).where(models.Link.short_code == short_code))
    return result.scalar_one_or_none()


async def get_owned_link_by_code(db: AsyncSession, owner_id: int, short_code: str) -> models.Link | None:
    result = await db.execute(
        select(models.Link).where(
            models.Link.short_code == short_code,
            models.Link.owner_id == owner_id,
        )
    )
    return result.scalar_one_or_none()


async def create_link(db: AsyncSession, payload: schemas.LinkCreate, owner: models.User) -> models.Link:
    expires_at = None
    if payload.expires_in_days:
        expires_at = utils.utc_now() + timedelta(days=payload.expires_in_days)

    for attempt in range(settings.max_generation_retries):
        short_code = payload.custom_code or utils.generate_short_code(settings.short_code_length)
        link = models.Link(
            owner_id=owner.id,
            short_code=short_code,
            original_url=str(payload.url),
            expires_at=expires_at,
        )
        db.add(link)
        try:
            await db.commit()
            await db.refresh(link)
            return link
        except IntegrityError as exc:
            await db.rollback()
            if payload.custom_code:
                raise DuplicateShortCodeError(f"Code '{payload.custom_code}' is already taken") from exc
            if attempt == settings.max_generation_retries - 1:
                raise ShortCodeGenerationError("Could not generate a unique short code, please retry") from exc

    raise ShortCodeGenerationError("Could not generate a unique short code, please retry")


async def list_links(db: AsyncSession, owner_id: int, skip: int = 0, limit: int = 20) -> tuple[int, list[models.Link]]:
    total_result = await db.execute(select(func.count(models.Link.id)).where(models.Link.owner_id == owner_id))
    total = total_result.scalar_one() or 0

    item_result = await db.execute(
        select(models.Link)
        .where(models.Link.owner_id == owner_id)
        .order_by(models.Link.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    items = list(item_result.scalars().all())
    return total, items


async def delete_link(db: AsyncSession, link: models.Link) -> None:
    await db.delete(link)
    await db.commit()


def is_expired(link: models.Link) -> bool:
    return utils.is_past(link.expires_at)
