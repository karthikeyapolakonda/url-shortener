"""Pure ASGI middlewares replacing Starlette's BaseHTTPMiddleware."""

from __future__ import annotations

import random
import re
from time import perf_counter
from uuid import uuid4

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..core.config import settings
from ..monitoring.metrics import REQUEST_COUNT, REQUEST_LATENCY, REQUESTS_IN_FLIGHT

logger = structlog.get_logger(__name__)

_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
    (b"content-security-policy", b"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"),
)
_HSTS_HEADER = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")


_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def sanitize_request_id(raw: str | None, fallback: str) -> str:
    """Prevent header reflection, log forging, and JSON injection via untrusted X-Request-Id."""
    if raw and _SAFE_REQUEST_ID_RE.fullmatch(raw):
        return raw
    return fallback


def _extract_header(scope: Scope, name: bytes) -> str | None:
    for header_name, header_value in scope.get("headers") or ():
        if header_name == name:
            return header_value.decode("latin-1")
    return None


class BodySizeLimitASGIMiddleware:
    """Reject oversized HTTP request bodies early with 413 Payload Too Large."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw_len = _extract_header(scope, b"content-length")
        if raw_len and raw_len.isdigit() and int(raw_len) > settings.max_request_body_bytes:
            body = (
                b'{"error":{"code":"payload_too_large","message":"Request body exceeds limit"},'
                b'"detail":"Request body exceeds limit"}'
            )
            await send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


class SecurityHeadersASGIMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        is_https = scope.get("scheme") == "https"
        path = scope.get("path", "")
        is_docs = path in ("/docs", "/redoc", "/docs/oauth2-redirect")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                existing = {name.lower() for name, _ in headers}
                for name, value in _SECURITY_HEADERS:
                    if is_docs and name == b"content-security-policy":
                        continue
                    if name not in existing:
                        headers.append((name, value))
                if is_https and _HSTS_HEADER[0] not in existing:
                    headers.append(_HSTS_HEADER)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequestContextASGIMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = sanitize_request_id(_extract_header(scope, b"x-request-id"), str(uuid4()))
        correlation_id = sanitize_request_id(_extract_header(scope, b"x-correlation-id"), request_id)
        traceparent = _extract_header(scope, b"traceparent")
        raw_trace = traceparent.split("-")[1] if (traceparent and traceparent.count("-") >= 3) else None
        trace_id = sanitize_request_id(raw_trace, request_id)

        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["correlation_id"] = correlation_id
        state["trace_id"] = trace_id

        started_at = perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Correlation-ID"] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            structlog.contextvars.clear_contextvars()
            structlog.contextvars.bind_contextvars(
                request_id=request_id,
                correlation_id=correlation_id,
                trace_id=trace_id,
                method=scope.get("method"),
                path=scope.get("path"),
            )
            logger.exception("request.failed")
            raise

        duration_ms = (perf_counter() - started_at) * 1000.0
        should_log = False
        if settings.access_log_enabled:
            if status_code >= 400 or duration_ms >= settings.slow_request_threshold_ms:
                should_log = True
            elif settings.access_log_sample_rate >= 1.0:
                should_log = True
            elif settings.access_log_sample_rate > 0.0 and random.random() < settings.access_log_sample_rate:
                should_log = True

        if should_log:
            structlog.contextvars.clear_contextvars()
            structlog.contextvars.bind_contextvars(
                request_id=request_id,
                correlation_id=correlation_id,
                trace_id=trace_id,
                method=scope.get("method"),
                path=scope.get("path"),
            )
            logger.info("request.completed", status_code=status_code, duration_ms=round(duration_ms, 2))


class MetricsASGIMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("path", "") == "/metrics":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "UNKNOWN")
        status_code = 500
        started_at = perf_counter()
        REQUESTS_IN_FLIGHT.inc()

        async def send_capture_status(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_capture_status)
        finally:
            elapsed = perf_counter() - started_at
            route = scope.get("route")
            route_path = getattr(route, "path", "__unmatched__")
            REQUEST_COUNT.labels(method, route_path, str(status_code)).inc()
            REQUEST_LATENCY.labels(method, route_path).observe(elapsed)
            REQUESTS_IN_FLIGHT.dec()
