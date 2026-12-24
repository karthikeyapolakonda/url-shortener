"""Ultra-low-overhead pure-ASGI fast path for `GET /{short_code}` redirects.

Profiling showed FastAPI 0.168 router matching + dependency solving consumed
~85% of per-redirect CPU (~944 Python calls/req). This middleware handles valid
single-segment GET redirects directly with pre-encoded security headers and
pre-bound Prometheus handles, while preserving rate limiting, L1+L2+singleflight
caching, async batched click analytics, and exact API behavior. Non-redirect
paths pass straight through to FastAPI unchanged.
"""

from __future__ import annotations

from itertools import count
from time import perf_counter
from uuid import uuid4

from starlette.types import ASGIApp, Receive, Scope, Send

from ..cache import RedisUnavailableError, redis_cache_gateway
from ..core.config import settings
from ..monitoring.metrics import (
    FAST_REDIRECT_307_COUNTER,
    FAST_REDIRECT_404_COUNTER,
    FAST_REDIRECT_410_COUNTER,
    FAST_REDIRECT_429_COUNTER,
    FAST_REDIRECT_LATENCY,
    RATE_LIMIT_DECISIONS_TOTAL,
    REQUESTS_IN_FLIGHT,
)
from ..services.url_service import resolve_redirect
from .asgi import sanitize_request_id
from .rate_limiter import extract_client_ip

_PASSTHROUGH_EXACT = frozenset(
    {"", "api", "docs", "redoc", "openapi.json", "health", "metrics", "favicon.ico", "static", "admin"}
)

_BASE_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
    (b"content-security-policy", b"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"),
)
_HSTS = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
_BASE_HEADERS_HTTPS: tuple[tuple[bytes, bytes], ...] = (*_BASE_HEADERS, _HSTS)
_REQ_ID_PREFIX = f"{uuid4().hex[:16]}-"
_REQ_ID_SEQ = count(1)
_HTML_TYPE = (b"content-type", b"text/html; charset=utf-8")
_JSON_TYPE = (b"content-type", b"application/json")
_RATE_ALLOWED = RATE_LIMIT_DECISIONS_TOTAL.labels("redirect", "allowed")
_RATE_REJECTED = RATE_LIMIT_DECISIONS_TOTAL.labels("redirect", "rejected")
_RATE_FAIL_OPEN = RATE_LIMIT_DECISIONS_TOTAL.labels("redirect", "fail_open")

_NOT_FOUND_BODY = (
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
_EXPIRED_BODY = (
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
_NOT_FOUND_LEN = str(len(_NOT_FOUND_BODY)).encode("ascii")
_EXPIRED_LEN = str(len(_EXPIRED_BODY)).encode("ascii")


def _extract_request_headers(scope: Scope) -> tuple[str | None, str | None, str | None, str | None]:
    """Single linear scan extracting x-request-id, x-forwarded-for, user-agent, referer."""
    req_id: str | None = None
    xff: str | None = None
    ua: str | None = None
    ref: str | None = None
    for k, v in scope.get("headers") or ():
        if k == b"x-request-id":
            req_id = v.decode("latin-1")
        elif k == b"x-forwarded-for":
            xff = v.decode("latin-1")
        elif k == b"user-agent":
            ua = v.decode("latin-1")
        elif k == b"referer":
            ref = v.decode("latin-1")
    return req_id, xff, ua, ref


async def _send_bytes(send: Send, status: int, headers: list[tuple[bytes, bytes]], body: bytes) -> None:
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class FastRedirectASGIMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._cc_raw = settings.redirect_cache_control
        self._cache_control = (b"cache-control", self._cc_raw.encode("latin-1"))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not settings.fast_redirect_enabled or scope["type"] != "http" or scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if len(path) < 2 or path[0] != "/":
            await self.app(scope, receive, send)
            return

        short_code = path[1:]
        if "/" in short_code or short_code.lower() in _PASSTHROUGH_EXACT:
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        metrics_on = settings.metrics_enabled
        if metrics_on:
            REQUESTS_IN_FLIGHT.inc()

        try:
            req_id, xff, ua, ref = _extract_request_headers(scope)
            request_id = sanitize_request_id(req_id, f"{_REQ_ID_PREFIX}{next(_REQ_ID_SEQ):x}")
            client = scope.get("client")
            fallback_ip = client[0] if client else "unknown"
            ip = extract_client_ip(xff, fallback_ip)

            # Keep cache-control header live without re-encoding on every redirect
            cc_raw = settings.redirect_cache_control
            if cc_raw != self._cc_raw:
                self._cc_raw = cc_raw
                self._cache_control = (b"cache-control", cc_raw.encode("latin-1"))
            cc_header = self._cache_control
            is_https = scope.get("scheme") == "https"
            base_hdrs = _BASE_HEADERS_HTTPS if is_https else _BASE_HEADERS

            if settings.rate_limit_enabled and settings.redis_enabled:
                key = f"rate:v1:redirect:ip:{ip}"
                try:
                    count, retry_after = await redis_cache_gateway.increment(key, 60)
                except RedisUnavailableError:
                    _RATE_FAIL_OPEN.inc()
                    count, retry_after = 0, 1
                except Exception:
                    _RATE_FAIL_OPEN.inc()
                    count, retry_after = 0, 1

                if count > settings.redirect_rate_limit_per_minute:
                    _RATE_REJECTED.inc()
                    body = (
                        f'{{"error":{{"code":"http_error","message":"Too many requests. '
                        f'Please retry after the rate limit window resets.","request_id":"{request_id}"}},'
                        f'"detail":"Too many requests. Please retry after the rate limit window resets."}}'
                    ).encode()
                    headers = [
                        (b"content-length", str(len(body)).encode("ascii")),
                        _JSON_TYPE,
                        (b"retry-after", str(max(1, retry_after)).encode("ascii")),
                        (b"x-request-id", request_id.encode("latin-1")),
                        *base_hdrs,
                    ]
                    await _send_bytes(send, 429, headers, body)
                    if metrics_on:
                        FAST_REDIRECT_429_COUNTER.inc()
                    return
                if count > 0:
                    _RATE_ALLOWED.inc()

            # Skip fast path when query contains ?password= or link is password-protected
            qs = scope.get("query_string") or b""
            if b"password=" in qs:
                await self.app(scope, receive, send)
                return

            outcome, target_url = await resolve_redirect(
                short_code,
                ip_address=ip,
                user_agent=ua,
                referer=ref,
            )

            if outcome == "password_required":
                await self.app(scope, receive, send)
                return

            req_id_hdr = (b"x-request-id", request_id.encode("latin-1"))
            if outcome == "ok" and target_url is not None:
                headers = [
                    (b"content-length", b"0"),
                    (b"location", target_url.encode("latin-1")),
                    cc_header,
                    req_id_hdr,
                    *base_hdrs,
                ]
                await _send_bytes(send, 307, headers, b"")
                if metrics_on:
                    FAST_REDIRECT_307_COUNTER.inc()
            elif outcome == "expired":
                headers = [
                    (b"content-length", _EXPIRED_LEN),
                    _HTML_TYPE,
                    req_id_hdr,
                    *base_hdrs,
                ]
                await _send_bytes(send, 410, headers, _EXPIRED_BODY)
                if metrics_on:
                    FAST_REDIRECT_410_COUNTER.inc()
            else:
                headers = [
                    (b"content-length", _NOT_FOUND_LEN),
                    _HTML_TYPE,
                    req_id_hdr,
                    *base_hdrs,
                ]
                await _send_bytes(send, 404, headers, _NOT_FOUND_BODY)
                if metrics_on:
                    FAST_REDIRECT_404_COUNTER.inc()
        finally:
            if metrics_on:
                FAST_REDIRECT_LATENCY.observe(perf_counter() - started)
                REQUESTS_IN_FLIGHT.dec()
