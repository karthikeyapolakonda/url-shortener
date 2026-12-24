"""Two-tier cache (L1 bounded LRU+TTL + L2 Redis) with negative caching,
eviction metrics, batch invalidation, and singleflight request coalescing."""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog

from ..core.config import settings
from ..models import Link, User
from ..monitoring.metrics import (
    CACHE_L1_ENTRIES,
    CACHE_REQUESTS_TOTAL,
    CACHE_SINGLEFLIGHT_COALESCED_TOTAL,
    L1_EVICTION_COUNTER,
    L1_HIT_COUNTER,
    L1_MISS_COUNTER,
    L1_NEG_HIT_COUNTER,
    L2_ERROR_COUNTER,
    L2_HIT_COUNTER,
    L2_MISS_COUNTER,
    L2_NEG_HIT_COUNTER,
)
from ..utils.short_code import as_utc
from .pubsub import invalidation_bus
from .redis_client import RedisUnavailableError, redis_cache_gateway

logger = structlog.get_logger(__name__)

_NEGATIVE_SENTINEL = "__MISSING__"
LINK_KEY_PREFIX = "url:v1:link:"
FENCE_KEY_PREFIX = "url:v1:fence:"
INVALIDATION_FENCE_TTL_SECONDS = 15
_MAX_EPOCH_ENTRIES = 50_000


@dataclass(frozen=True, slots=True)
class CachedLink:
    link_id: int | None
    short_code: str
    original_url: str
    is_active: bool
    expires_at_ts: float | None
    has_password: bool = False


@dataclass(frozen=True, slots=True)
class CachedUser:
    id: int
    email: str
    is_active: bool
    created_at_iso: str
    role: str = "user"
    is_verified: bool = False
    max_links: int = 10_000
    api_quota_per_minute: int = 120


class _TTLLRUCache:
    def __init__(self, max_size: int, track_evictions: bool = False) -> None:
        self._max_size = max_size
        self._track_evictions = track_evictions
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._hits_since_promote = 0
        self.evictions = 0

    def set_max_size(self, max_size: int) -> None:
        self._max_size = max_size
        while len(self._items) > self._max_size:
            self._items.popitem(last=False)
            self.evictions += 1
            if self._track_evictions:
                L1_EVICTION_COUNTER.inc()

    def get(self, key: str) -> tuple[bool, Any]:
        entry = self._items.get(key)
        if entry is None:
            return False, None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            self._items.pop(key, None)
            return False, None
        # Sampled LRU promotion avoids mutating OrderedDict pointers on every hot hit
        self._hits_since_promote += 1
        if (self._hits_since_promote & 7) == 0:
            self._items.move_to_end(key)
        return True, value

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        if ttl_seconds <= 0:
            return
        already_present = key in self._items
        self._items[key] = (time.monotonic() + ttl_seconds, value)
        if already_present:
            self._items.move_to_end(key)
        while len(self._items) > self._max_size:
            self._items.popitem(last=False)
            self.evictions += 1
            if self._track_evictions:
                L1_EVICTION_COUNTER.inc()

    def delete(self, key: str) -> None:
        self._items.pop(key, None)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


_l1_links = _TTLLRUCache(settings.l1_cache_max_size, track_evictions=True)
_l1_users = _TTLLRUCache(settings.user_cache_max_size, track_evictions=False)
_inflight_lookups: dict[str, asyncio.Future[CachedLink | None]] = {}
_l1_epochs: OrderedDict[str, int] = OrderedDict()
_l1_epoch_floor = 0

_l1_stats = {"hits": 0, "negative_hits": 0, "misses": 0}
_l2_stats = {"hits": 0, "negative_hits": 0, "misses": 0, "errors": 0}
_singleflight_coalesced = 0
_singleflight_leaders = 0
_singleflight_fenced_skips = 0
_l1_gauge_tick = 0


def link_cache_key(short_code: str) -> str:
    return f"{LINK_KEY_PREFIX}{short_code}"


def link_fence_key(short_code: str) -> str:
    return f"{FENCE_KEY_PREFIX}{short_code}"


def _key_epoch(short_code: str) -> int:
    return _l1_epochs.get(short_code, _l1_epoch_floor)


def _bump_local_epoch(short_codes: list[str]) -> None:
    global _l1_epoch_floor
    for code in short_codes:
        next_val = max(_l1_epochs.get(code, _l1_epoch_floor), _l1_epoch_floor) + 1
        _l1_epochs[code] = next_val
        _l1_epochs.move_to_end(code)
    while len(_l1_epochs) > _MAX_EPOCH_ENTRIES:
        _, evicted_epoch = _l1_epochs.popitem(last=False)
        if evicted_epoch > _l1_epoch_floor:
            _l1_epoch_floor = evicted_epoch


def get_singleflight_stats() -> dict[str, int]:
    return {
        "leaders": _singleflight_leaders,
        "coalesced_waiters": _singleflight_coalesced,
        "fenced_stale_skips": _singleflight_fenced_skips,
        "active_inflight": len(_inflight_lookups),
    }


def _ttl_for_link(expires_at_ts: float | None) -> int:
    ttl = settings.redis_cache_ttl_seconds
    if expires_at_ts is not None:
        seconds_until_expiry = int(expires_at_ts - time.time())
        ttl = min(ttl, max(1, seconds_until_expiry))
    return ttl


def _l1_ttl_for_link(expires_at_ts: float | None) -> float:
    ttl = settings.l1_cache_ttl_seconds
    if expires_at_ts is not None:
        ttl = min(ttl, max(0.0, expires_at_ts - time.time()))
    return ttl


def _serialize_cached_link(item: CachedLink) -> str:
    return json.dumps(
        {
            "id": item.link_id,
            "short_code": item.short_code,
            "original_url": item.original_url,
            "is_active": item.is_active,
            "expires_at_ts": item.expires_at_ts,
            "has_password": item.has_password,
        },
        separators=(",", ":"),
    )


def _deserialize_cached_link(raw: Any) -> CachedLink | str | None:
    if raw == _NEGATIVE_SENTINEL:
        return _NEGATIVE_SENTINEL
    if isinstance(raw, CachedLink):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("original_url"), str):
        return None
    expires_ts = data.get("expires_at_ts")
    if expires_ts is None and isinstance(data.get("expires_at"), str):
        expires_ts = as_utc(datetime.fromisoformat(data["expires_at"])).timestamp()
    link_id = data.get("id")
    return CachedLink(
        link_id=int(link_id) if isinstance(link_id, int) else None,
        short_code=str(data.get("short_code", "")),
        original_url=data["original_url"],
        is_active=bool(data.get("is_active", False)),
        expires_at_ts=float(expires_ts) if isinstance(expires_ts, (int, float)) else None,
        has_password=bool(data.get("has_password", False)),
    )


def _maybe_update_l1_gauge() -> None:
    global _l1_gauge_tick
    _l1_gauge_tick += 1
    if (_l1_gauge_tick & 15) == 0:
        CACHE_L1_ENTRIES.set(len(_l1_links))


def to_cached_link(
    *,
    link_id: int | None,
    short_code: str,
    original_url: str,
    is_active: bool,
    expires_at: Any,
    has_password: bool = False,
) -> CachedLink:
    expires_at_ts = as_utc(expires_at).timestamp() if expires_at is not None else None
    return CachedLink(
        link_id=link_id,
        short_code=short_code,
        original_url=original_url,
        is_active=is_active,
        expires_at_ts=expires_at_ts,
        has_password=has_password,
    )


async def get_cached_link(short_code: str) -> tuple[bool, CachedLink | None]:
    """Returns (found, value). When found=True and value=None, it is a negative cache hit."""
    if not settings.cache_enabled:
        return False, None

    if settings.l1_cache_enabled:
        found, value = _l1_links.get(short_code)
        if found:
            if value is _NEGATIVE_SENTINEL:
                _l1_stats["negative_hits"] += 1
                L1_NEG_HIT_COUNTER.inc()
                return True, None
            _l1_stats["hits"] += 1
            L1_HIT_COUNTER.inc()
            return True, value
        _l1_stats["misses"] += 1
        L1_MISS_COUNTER.inc()

    if not settings.redis_enabled:
        return False, None

    epoch_before = _key_epoch(short_code)
    try:
        raw = await redis_cache_gateway.get(link_cache_key(short_code))
    except RedisUnavailableError:
        _l2_stats["errors"] += 1
        L2_ERROR_COUNTER.inc()
        return False, None
    except Exception as exc:
        _l2_stats["errors"] += 1
        L2_ERROR_COUNTER.inc()
        logger.warning("redis.cache_get_failed", error_type=type(exc).__name__, short_code=short_code)
        return False, None

    if raw is None:
        _l2_stats["misses"] += 1
        L2_MISS_COUNTER.inc()
        return False, None

    parsed = _deserialize_cached_link(raw)
    if parsed is _NEGATIVE_SENTINEL:
        _l2_stats["negative_hits"] += 1
        L2_NEG_HIT_COUNTER.inc()
        if settings.l1_cache_enabled and _key_epoch(short_code) == epoch_before:
            _l1_links.set(short_code, _NEGATIVE_SENTINEL, settings.l1_negative_cache_ttl_seconds)
            _maybe_update_l1_gauge()
        return True, None
    if parsed is None:
        await invalidate_link_cache(short_code)
        _l2_stats["misses"] += 1
        L2_MISS_COUNTER.inc()
        return False, None

    _l2_stats["hits"] += 1
    L2_HIT_COUNTER.inc()
    if settings.l1_cache_enabled and _key_epoch(short_code) == epoch_before:
        _l1_links.set(short_code, parsed, _l1_ttl_for_link(parsed.expires_at_ts))
        _maybe_update_l1_gauge()
    return True, parsed


async def cache_link_entry(entry: CachedLink, *, skip_l1: bool = False, if_unfenced: bool = False) -> None:
    if not settings.cache_enabled:
        return
    if not entry.is_active:
        await cache_negative_link(entry.short_code, skip_l1=skip_l1, if_unfenced=if_unfenced)
        return
    if entry.expires_at_ts is not None and entry.expires_at_ts <= time.time():
        return
    if not skip_l1 and settings.l1_cache_enabled:
        _l1_links.set(entry.short_code, entry, _l1_ttl_for_link(entry.expires_at_ts))
        _maybe_update_l1_gauge()
    if not settings.redis_enabled:
        return
    try:
        # Skip JSON round-trip overhead only for in-process memory fallback; real Redis always stores JSON.
        payload: Any = entry if redis_cache_gateway.is_memory else _serialize_cached_link(entry)
        ttl = _ttl_for_link(entry.expires_at_ts)
        if if_unfenced:
            await redis_cache_gateway.set_if_unfenced(
                link_cache_key(entry.short_code),
                link_fence_key(entry.short_code),
                payload,
                ttl,
            )
        else:
            await redis_cache_gateway.set(
                link_cache_key(entry.short_code),
                payload,
                ttl,
            )
    except RedisUnavailableError:
        return
    except Exception as exc:
        logger.warning("redis.cache_set_failed", error_type=type(exc).__name__, short_code=entry.short_code)


async def cache_link(link: Link) -> None:
    entry = to_cached_link(
        link_id=link.id,
        short_code=link.short_code,
        original_url=link.original_url,
        is_active=link.is_active,
        expires_at=link.expires_at,
        has_password=bool(link.password_hash),
    )
    await cache_link_entry(entry)


async def cache_negative_link(short_code: str, *, skip_l1: bool = False, if_unfenced: bool = False) -> None:
    if not settings.cache_enabled:
        return
    if not skip_l1 and settings.l1_cache_enabled:
        _l1_links.set(short_code, _NEGATIVE_SENTINEL, settings.l1_negative_cache_ttl_seconds)
        _maybe_update_l1_gauge()
    if not settings.redis_enabled:
        return
    try:
        if if_unfenced:
            await redis_cache_gateway.set_if_unfenced(
                link_cache_key(short_code),
                link_fence_key(short_code),
                _NEGATIVE_SENTINEL,
                settings.redis_negative_cache_ttl_seconds,
            )
        else:
            await redis_cache_gateway.set(
                link_cache_key(short_code),
                _NEGATIVE_SENTINEL,
                settings.redis_negative_cache_ttl_seconds,
            )
    except RedisUnavailableError:
        return
    except Exception as exc:
        logger.warning("redis.negative_cache_set_failed", error_type=type(exc).__name__, short_code=short_code)


def evict_local_l1(short_codes: list[str]) -> None:
    """Evict keys from this replica's L1 cache and bump local fence epochs."""
    _bump_local_epoch(short_codes)
    for code in short_codes:
        _l1_links.delete(code)
        _inflight_lookups.pop(code, None)
    CACHE_L1_ENTRIES.set(len(_l1_links))


async def cache_links_batch(links: list[Link]) -> None:
    """Warm L1 and L2 Redis in one pipeline for bulk creates and startup prewarm."""
    if not settings.cache_enabled or not links:
        return
    now_ts = time.time()
    use_mem = redis_cache_gateway.is_memory
    redis_items: list[tuple[str, Any, int]] = []
    for link in links:
        if not link.is_active:
            continue
        entry = to_cached_link(
            link_id=link.id,
            short_code=link.short_code,
            original_url=link.original_url,
            is_active=link.is_active,
            expires_at=link.expires_at,
            has_password=bool(link.password_hash),
        )
        if entry.expires_at_ts is not None and entry.expires_at_ts <= now_ts:
            continue
        if settings.l1_cache_enabled:
            _l1_links.set(entry.short_code, entry, _l1_ttl_for_link(entry.expires_at_ts))
        if settings.redis_enabled:
            redis_items.append(
                (
                    link_cache_key(entry.short_code),
                    entry if use_mem else _serialize_cached_link(entry),
                    _ttl_for_link(entry.expires_at_ts),
                )
            )
    if settings.l1_cache_enabled:
        CACHE_L1_ENTRIES.set(len(_l1_links))
    if redis_items:
        try:
            await redis_cache_gateway.set_many(redis_items)
        except RedisUnavailableError:
            return
        except Exception as exc:
            logger.warning("redis.cache_set_many_failed", error_type=type(exc).__name__, count=len(redis_items))


async def invalidate_link_cache(short_code: str) -> None:
    _bump_local_epoch([short_code])
    _l1_links.delete(short_code)
    _inflight_lookups.pop(short_code, None)
    CACHE_L1_ENTRIES.set(len(_l1_links))
    if not settings.redis_enabled:
        return
    try:
        await redis_cache_gateway.delete_and_fence(
            link_cache_key(short_code),
            link_fence_key(short_code),
            INVALIDATION_FENCE_TTL_SECONDS,
        )
    except RedisUnavailableError:
        return
    except Exception as exc:
        logger.warning("redis.cache_delete_failed", error_type=type(exc).__name__, short_code=short_code)
    await invalidation_bus.publish_invalidation([short_code])


async def invalidate_link_caches(short_codes: list[str]) -> None:
    if not short_codes:
        return
    evict_local_l1(short_codes)
    if not settings.redis_enabled:
        return
    try:
        await redis_cache_gateway.delete_many_and_fence(
            [(link_cache_key(code), link_fence_key(code)) for code in short_codes],
            INVALIDATION_FENCE_TTL_SECONDS,
        )
    except RedisUnavailableError:
        return
    except Exception as exc:
        logger.warning("redis.cache_delete_many_failed", error_type=type(exc).__name__, count=len(short_codes))
    await invalidation_bus.publish_invalidation(short_codes)


async def resolve_link_singleflight(
    short_code: str,
    loader: Callable[[], Awaitable[CachedLink | None]],
) -> CachedLink | None:
    """Coalesce concurrent cache misses for the same short_code into 1 DB query with invalidation fencing."""
    global _singleflight_coalesced, _singleflight_leaders, _singleflight_fenced_skips
    if not settings.cache_enabled:
        return await loader()

    existing_future = _inflight_lookups.get(short_code)
    if existing_future is not None:
        _singleflight_coalesced += 1
        CACHE_SINGLEFLIGHT_COALESCED_TOTAL.inc()
        return await asyncio.shield(existing_future)

    loop = asyncio.get_running_loop()
    future: asyncio.Future[CachedLink | None] = loop.create_future()
    _inflight_lookups[short_code] = future
    _singleflight_leaders += 1
    epoch_before = _key_epoch(short_code)
    try:
        entry = await loader()
        stale = _key_epoch(short_code) != epoch_before
        if stale:
            # A delete/update/invalidation occurred while loader() was in flight; never resurrect stale data.
            _singleflight_fenced_skips += 1
            future.set_result(entry)
            return entry
        if entry is None or not entry.is_active:
            if settings.l1_cache_enabled:
                _l1_links.set(short_code, _NEGATIVE_SENTINEL, settings.l1_negative_cache_ttl_seconds)
                _maybe_update_l1_gauge()
            # Unblock coalesced waiters once L1 is populated instead of stalling them on L2 Redis SET
            future.set_result(entry)
            await cache_negative_link(short_code, skip_l1=True, if_unfenced=True)
        else:
            if settings.l1_cache_enabled and (entry.expires_at_ts is None or entry.expires_at_ts > time.time()):
                _l1_links.set(short_code, entry, _l1_ttl_for_link(entry.expires_at_ts))
                _maybe_update_l1_gauge()
            future.set_result(entry)
            await cache_link_entry(entry, skip_l1=True, if_unfenced=True)
        return entry
    except BaseException as exc:
        if not future.done():
            future.set_exception(exc)
        raise
    finally:
        if _inflight_lookups.get(short_code) is future:
            _inflight_lookups.pop(short_code, None)


def get_cached_user(email: str) -> CachedUser | None:
    if not settings.cache_enabled or settings.user_cache_ttl_seconds <= 0:
        return None
    found, value = _l1_users.get(email.lower())
    if found:
        CACHE_REQUESTS_TOTAL.labels("user", "hit").inc()
        return value
    CACHE_REQUESTS_TOTAL.labels("user", "miss").inc()
    return None


def cache_user(user: User) -> CachedUser:
    cached = CachedUser(
        id=user.id,
        email=user.email,
        is_active=user.is_active,
        created_at_iso=as_utc(user.created_at).isoformat(),
        role=getattr(user, "role", "user") or "user",
        is_verified=bool(getattr(user, "is_verified", False)),
        max_links=int(getattr(user, "max_links", settings.default_user_max_links) or settings.default_user_max_links),
        api_quota_per_minute=int(
            getattr(user, "api_quota_per_minute", settings.default_user_api_quota_per_minute)
            or settings.default_user_api_quota_per_minute
        ),
    )
    if settings.cache_enabled and settings.user_cache_ttl_seconds > 0:
        _l1_users.set(user.email.lower(), cached, settings.user_cache_ttl_seconds)
    return cached


def invalidate_user_cache(email: str) -> None:
    _l1_users.delete(email.lower())


def get_cache_stats() -> dict[str, Any]:
    l1_total = _l1_stats["hits"] + _l1_stats["negative_hits"] + _l1_stats["misses"]
    l1_hit_rate = ((_l1_stats["hits"] + _l1_stats["negative_hits"]) / l1_total) if l1_total else 0.0
    l2_total = _l2_stats["hits"] + _l2_stats["negative_hits"] + _l2_stats["misses"]
    l2_hit_rate = ((_l2_stats["hits"] + _l2_stats["negative_hits"]) / l2_total) if l2_total else 0.0
    return {
        "enabled": settings.cache_enabled,
        "l1": {
            "enabled": settings.cache_enabled and settings.l1_cache_enabled,
            "entries": len(_l1_links),
            "max_size": _l1_links._max_size,
            "evictions": _l1_links.evictions,
            "ttl_seconds": settings.l1_cache_ttl_seconds,
            "hits": _l1_stats["hits"],
            "negative_hits": _l1_stats["negative_hits"],
            "misses": _l1_stats["misses"],
            "hit_rate": round(l1_hit_rate, 4),
        },
        "l2": {
            "enabled": settings.cache_enabled and settings.redis_enabled,
            "hits": _l2_stats["hits"],
            "negative_hits": _l2_stats["negative_hits"],
            "misses": _l2_stats["misses"],
            "errors": _l2_stats["errors"],
            "hit_rate": round(l2_hit_rate, 4),
        },
        "singleflight_coalesced": _singleflight_coalesced,
        "user_cache_entries": len(_l1_users),
        "pubsub": invalidation_bus.stats(),
    }


def reset_local_caches_for_tests() -> None:
    global _singleflight_coalesced
    _l1_links.clear()
    _l1_links.evictions = 0
    _l1_links.set_max_size(settings.l1_cache_max_size)
    _l1_users.clear()
    _inflight_lookups.clear()
    for k in _l1_stats:
        _l1_stats[k] = 0
    for k in _l2_stats:
        _l2_stats[k] = 0
    _singleflight_coalesced = 0
    CACHE_L1_ENTRIES.set(0)
