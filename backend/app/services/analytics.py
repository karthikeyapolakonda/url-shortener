from sqlalchemy import select, update

from .. import models
from ..database import AsyncSessionLocal


async def record_click_event(
    *,
    short_code: str,
    ip_address: str | None,
    user_agent: str | None,
    referer: str | None,
) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(models.Link.id).where(models.Link.short_code == short_code))
        link_id = result.scalar_one_or_none()
        if link_id is None:
            return

        db.add(
            models.ClickEvent(
                link_id=link_id,
                short_code=short_code,
                ip_address=ip_address,
                user_agent=user_agent[:512] if user_agent else None,
                referer=referer[:2048] if referer else None,
            )
        )
        await db.execute(
            update(models.Link)
            .where(models.Link.id == link_id)
            .values(clicks=models.Link.clicks + 1)
        )
        await db.commit()
