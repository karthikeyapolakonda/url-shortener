from dataclasses import dataclass

import structlog
from fastapi import HTTPException, Request, status

from ..config import settings
from .redis_client import redis_gateway

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class RateLimit:
    requests: int
    window_seconds: int


RATE_LIMITS: dict[str, RateLimit] = {
    "login": RateLimit(5, 60),
    "register": RateLimit(3, 60),
    "redirect": RateLimit(120, 60),
    "create_link": RateLimit(20, 60),
    "delete_link": RateLimit(30, 60),
}


def client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",", maxsplit=1)[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    async def check(self, name: str, request: Request, subject: str | None = None) -> None:
        if not settings.rate_limit_enabled:
            return

        limit = RATE_LIMITS[name]
        identity = subject or f"ip:{client_ip(request)}"
        key = f"rate:{name}:{identity}"

        try:
            count, retry_after = await redis_gateway.increment(key, limit.window_seconds)
        except Exception as exc:
            logger.warning("redis.rate_limit_failed_open", error=str(exc), bucket=name)
            return

        if count > limit.requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please retry after the rate limit window resets.",
                headers={"Retry-After": str(max(1, retry_after))},
            )


rate_limiter = RateLimiter()
