from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from .. import crud, utils
from ..database import get_db
from ..services.analytics import record_click_event
from ..services.cache import cache_link, get_cached_link
from ..services.rate_limit import client_ip, rate_limiter

router = APIRouter(tags=["redirect"])

_ERROR_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#1C1B19;
         color:#EDE6D6; display:flex; align-items:center; justify-content:center;
         height:100vh; margin:0; }}
  .box {{ text-align:center; }}
  h1 {{ font-size: 4rem; margin: 0 0 .25rem; letter-spacing: .05em; }}
  p {{ color:#9a9082; margin:0; }}
</style></head>
<body><div class="box"><h1>{title}</h1><p>{message}</p></div></body></html>"""


@router.get("/{short_code}")
async def redirect_to_url(
    short_code: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """The actual redirect a browser hits when someone opens a short link.
    Registered after /api/* and /health so it never shadows them."""
    await rate_limiter.check("redirect", request)

    cached = await get_cached_link(short_code)
    if cached is not None:
        expires_at = cached.get("expires_at")
        if isinstance(expires_at, str) and utils.is_past(datetime.fromisoformat(expires_at)):
            return HTMLResponse(
                _ERROR_PAGE.format(title="410", message="This short link has expired."),
                status_code=410,
            )
        if cached.get("is_active") is True and isinstance(cached.get("original_url"), str):
            background_tasks.add_task(
                record_click_event,
                short_code=short_code,
                ip_address=client_ip(request),
                user_agent=request.headers.get("user-agent"),
                referer=request.headers.get("referer"),
            )
            return RedirectResponse(url=cached["original_url"], status_code=307)

    link = await crud.get_link_by_code(db, short_code)

    if not link or not link.is_active:
        return HTMLResponse(
            _ERROR_PAGE.format(title="404", message="This short link doesn't exist."),
            status_code=404,
        )

    if crud.is_expired(link):
        return HTMLResponse(
            _ERROR_PAGE.format(title="410", message="This short link has expired."),
            status_code=410,
        )

    await cache_link(link)
    background_tasks.add_task(
        record_click_event,
        short_code=short_code,
        ip_address=client_ip(request),
        user_agent=request.headers.get("user-agent"),
        referer=request.headers.get("referer"),
    )
    return RedirectResponse(url=link.original_url, status_code=307)
