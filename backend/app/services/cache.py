import json

import structlog

from .. import models, utils
from ..config import settings
from .redis_client import redis_gateway

logger = structlog.get_logger(__name__)


def _cache_key(short_code: str) -> str:
    return f"link:{short_code}"


def _ttl_for_link(link: models.Link) -> int:
    ttl = settings.redis_cache_ttl_seconds
    if link.expires_at is not None:
        seconds_until_expiry = int((utils.as_utc(link.expires_at) - utils.utc_now()).total_seconds())
        ttl = min(ttl, max(1, seconds_until_expiry))
    return ttl


async def get_cached_link(short_code: str) -> dict[str, object] | None:
    try:
        raw = await redis_gateway.get(_cache_key(short_code))
    except Exception as exc:
        logger.warning("redis.cache_get_failed", error=str(exc), short_code=short_code)
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        await invalidate_link_cache(short_code)
        return None


async def cache_link(link: models.Link) -> None:
    if utils.is_past(link.expires_at):
        return
    payload = {
        "short_code": link.short_code,
        "original_url": link.original_url,
        "is_active": link.is_active,
        "expires_at": utils.as_utc(link.expires_at).isoformat() if link.expires_at else None,
    }
    try:
        await redis_gateway.set(_cache_key(link.short_code), json.dumps(payload), _ttl_for_link(link))
    except Exception as exc:
        logger.warning("redis.cache_set_failed", error=str(exc), short_code=link.short_code)


async def invalidate_link_cache(short_code: str) -> None:
    try:
        await redis_gateway.delete(_cache_key(short_code))
    except Exception as exc:
        logger.warning("redis.cache_delete_failed", error=str(exc), short_code=short_code)
