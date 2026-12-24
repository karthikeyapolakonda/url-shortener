import html

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ...core.config import settings
from ...middleware.rate_limiter import client_ip, rate_limiter
from ...services.analytics_service import analytics_buffer
from ...services.url_service import URLService, resolve_redirect
from ..dependencies import get_url_service

router = APIRouter(tags=["redirect"])

_NOT_FOUND_BYTES = (
    b"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>404</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#1C1B19;
         color:#EDE6D6; display:flex; align-items:center; justify-content:center;
         height:100vh; margin:0; }
  .box { text-align:center; }
  h1 { font-size: 4rem; margin: 0 0 .25rem; letter-spacing: .05em; }
  p { color:#9a9082; margin:0; }
</style></head>
<body><div class="box"><h1>404</h1><p>This short link doesn't exist.</p></div></body></html>"""
)

_EXPIRED_BYTES = (
    b"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>410</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#1C1B19;
         color:#EDE6D6; display:flex; align-items:center; justify-content:center;
         height:100vh; margin:0; }
  .box { text-align:center; }
  h1 { font-size: 4rem; margin: 0 0 .25rem; letter-spacing: .05em; }
  p { color:#9a9082; margin:0; }
</style></head>
<body><div class="box"><h1>410</h1><p>This short link has expired.</p></div></body></html>"""
)


def _password_page(short_code: str, error: bool = False) -> bytes:
    msg = "<p style='color:#f87171'>Incorrect password. Try again.</p>" if error else ""
    safe_code = html.escape(short_code, quote=True)
    return (
        f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Password Required</title></head>
<body style="font-family:sans-serif;background:#1C1B19;color:#EDE6D6;display:flex;
align-items:center;justify-content:center;height:100vh;margin:0">
<form method="post" action="/{safe_code}/unlock" style="text-align:center">
<h2>Protected Link</h2>{msg}
<input type="password" name="password" placeholder="Enter password" required style="padding:.5rem"/>
<button type="submit" style="padding:.5rem 1rem">Unlock</button>
</form></body></html>"""
    ).encode()


def _geo_country(request: Request) -> str | None:
    hdr = settings.trusted_geo_country_header
    return request.headers.get(hdr) if hdr else None


@router.get("/{short_code}")
async def redirect_to_url(
    short_code: str,
    request: Request,
    password: str | None = Query(None, max_length=128),
    service: URLService = Depends(get_url_service),
):
    """Temporary redirect endpoint (registered last so it never shadows API routes)."""
    await rate_limiter.check("redirect", request)

    outcome, target_url = await resolve_redirect(
        short_code,
        ip_address=client_ip(request),
        user_agent=request.headers.get("user-agent"),
        referer=request.headers.get("referer"),
        country=_geo_country(request),
    )

    if outcome == "ok" and target_url is not None:
        return RedirectResponse(
            url=target_url,
            status_code=307,
            headers={"Cache-Control": settings.redirect_cache_control},
        )
    if outcome == "password_required":
        if password:
            await rate_limiter.check("login", request)
            pw_status, unlocked_url = await service.verify_link_password_status(short_code, password)
            if pw_status == "expired":
                return HTMLResponse(content=_EXPIRED_BYTES, status_code=410)
            if pw_status == "ok" and unlocked_url:
                await analytics_buffer.ingest_event(
                    link_id=None,
                    short_code=short_code,
                    ip_address=client_ip(request),
                    user_agent=request.headers.get("user-agent"),
                    referer=request.headers.get("referer"),
                    country=_geo_country(request),
                )
                return RedirectResponse(
                    url=unlocked_url,
                    status_code=307,
                    headers={"Cache-Control": settings.redirect_cache_control},
                )
            return HTMLResponse(content=_password_page(short_code, error=True), status_code=401)
        return HTMLResponse(content=_password_page(short_code, error=False), status_code=401)
    if outcome == "expired":
        return HTMLResponse(content=_EXPIRED_BYTES, status_code=410)
    return HTMLResponse(content=_NOT_FOUND_BYTES, status_code=404)


@router.post("/{short_code}/unlock")
async def unlock_protected_link(
    short_code: str,
    request: Request,
    password: str = Form(..., min_length=1, max_length=128),
    service: URLService = Depends(get_url_service),
):
    await rate_limiter.check("login", request)
    pw_status, target_url = await service.verify_link_password_status(short_code, password)
    if pw_status == "expired":
        return HTMLResponse(content=_EXPIRED_BYTES, status_code=410)
    if pw_status == "ok" and target_url:
        await analytics_buffer.ingest_event(
            link_id=None,
            short_code=short_code,
            ip_address=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            referer=request.headers.get("referer"),
            country=_geo_country(request),
        )
        return RedirectResponse(
            url=target_url,
            status_code=307,
            headers={"Cache-Control": settings.redirect_cache_control},
        )
    return HTMLResponse(content=_password_page(short_code, error=True), status_code=401)
