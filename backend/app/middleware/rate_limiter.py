from dataclasses import dataclass

import structlog
from fastapi import HTTPException, Request, status

from ..cache import RedisUnavailableError, redis_cache_gateway
from ..core.config import settings
from ..monitoring.metrics import RATE_LIMIT_DECISIONS_TOTAL

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class RateLimit:
    requests: int
    window_seconds: int


def _limit_for_bucket(name: str) -> RateLimit:
    limits = {
        "login": RateLimit(settings.login_rate_limit_per_minute, 60),
        "register": RateLimit(settings.register_rate_limit_per_minute, 60),
        "redirect": RateLimit(settings.redirect_rate_limit_per_minute, 60),
        "create_link": RateLimit(settings.create_link_rate_limit_per_minute, 60),
        "update_link": RateLimit(settings.update_link_rate_limit_per_minute, 60),
        "delete_link": RateLimit(settings.delete_link_rate_limit_per_minute, 60),
        "abuse_report": RateLimit(settings.abuse_report_rate_limit_per_minute, 60),
    }
    return limits[name]


def extract_client_ip(forwarded_for: str | None, fallback_host: str) -> str:
    """Resolve client IP from X-Forwarded-For using rightmost trusted proxy hops.

    Nginx/Render append the peer IP on the right ($proxy_add_x_forwarded_for), so
    reading parts[0] lets clients spoof arbitrary IPs to bypass rate limits.
    """
    if settings.trust_proxy_headers and forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if parts:
            hops = max(1, settings.trusted_proxy_hops)
            return parts[-hops] if len(parts) >= hops else parts[0]
    return fallback_host


def client_ip(request: Request) -> str:
    fallback = request.client.host if request.client else "unknown"
    return extract_client_ip(request.headers.get("x-forwarded-for"), fallback)


class RateLimiter:
    async def check(self, name: str, request: Request, subject: str | None = None) -> None:
        if not settings.rate_limit_enabled or not settings.redis_enabled:
            return

        limit = _limit_for_bucket(name)
        identity = subject or f"ip:{client_ip(request)}"
        key = f"rate:v1:{name}:{identity}"

        try:
            count, retry_after = await redis_cache_gateway.increment(key, limit.window_seconds)
        except RedisUnavailableError:
            RATE_LIMIT_DECISIONS_TOTAL.labels(name, "fail_open").inc()
            return
        except Exception as exc:
            RATE_LIMIT_DECISIONS_TOTAL.labels(name, "fail_open").inc()
            logger.warning("redis.rate_limit_failed_open", error_type=type(exc).__name__, bucket=name)
            return

        if count > limit.requests:
            RATE_LIMIT_DECISIONS_TOTAL.labels(name, "rejected").inc()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please retry after the rate limit window resets.",
                headers={"Retry-After": str(max(1, retry_after))},
            )

        RATE_LIMIT_DECISIONS_TOTAL.labels(name, "allowed").inc()


rate_limiter = RateLimiter()
