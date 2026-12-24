"""Cross-replica L1 cache invalidation over Redis Pub/Sub.

When any replica updates, deletes, or expires a link, it publishes the affected
short_codes to `url:v1:invalidate`. Peer replicas evict them from local L1
memory within ~1 ms, allowing safe longer L1 TTLs with near-instant consistency.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import suppress
from uuid import uuid4

import structlog

from ..core.config import settings
from ..monitoring.metrics import CACHE_PUBSUB_INVALIDATIONS_TOTAL
from .redis_client import RedisUnavailableError, redis_cache_gateway

logger = structlog.get_logger(__name__)

INVALIDATE_CHANNEL = "url:v1:invalidate"
_PUBLISHED_COUNTER = CACHE_PUBSUB_INVALIDATIONS_TOTAL.labels("published")
_RECEIVED_COUNTER = CACHE_PUBSUB_INVALIDATIONS_TOTAL.labels("received")
_BACKOFF_INITIAL_SECONDS = 0.5
_BACKOFF_MAX_SECONDS = 30.0


class CacheInvalidationBus:
    def __init__(self) -> None:
        self._node_id = uuid4().hex
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._evict_callback: Callable[[list[str]], None] | None = None
        self._published = 0
        self._received = 0
        self._reconnects = 0

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, evict_callback: Callable[[list[str]], None]) -> None:
        self._evict_callback = evict_callback
        if not settings.cache_pubsub_enabled or not settings.redis_enabled or redis_cache_gateway.is_memory:
            return
        if self._task is None or self._task.done():
            self._stop_event = asyncio.Event()
            self._task = asyncio.create_task(self._listen_loop(), name="cache-invalidation-subscriber")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._stop_event.set()
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    async def publish_invalidation(self, short_codes: list[str]) -> None:
        if not short_codes or not settings.cache_pubsub_enabled or not settings.redis_enabled:
            return
        if redis_cache_gateway.is_memory:
            return
        payload = json.dumps({"origin": self._node_id, "codes": short_codes}, separators=(",", ":"))
        try:
            await redis_cache_gateway.publish(INVALIDATE_CHANNEL, payload)
            self._published += len(short_codes)
            _PUBLISHED_COUNTER.inc(len(short_codes))
        except RedisUnavailableError:
            return
        except Exception as exc:
            logger.warning("cache.pubsub_publish_failed", error_type=type(exc).__name__)

    def handle_raw_message(self, data: str) -> int:
        """Parse and apply an invalidation message; ignores echoes from this replica."""
        if not self._evict_callback:
            return 0
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            return 0
        if not isinstance(payload, dict) or payload.get("origin") == self._node_id:
            return 0
        codes = payload.get("codes")
        if not isinstance(codes, list):
            return 0
        clean = [str(code) for code in codes if isinstance(code, str)]
        if not clean:
            return 0
        self._evict_callback(clean)
        self._received += len(clean)
        _RECEIVED_COUNTER.inc(len(clean))
        return len(clean)

    async def _listen_loop(self) -> None:
        backoff = _BACKOFF_INITIAL_SECONDS
        while not self._stop_event.is_set():
            pubsub_client = None
            pubsub = None
            try:
                pubsub_client = redis_cache_gateway.create_pubsub_client()
                if pubsub_client is None:
                    return
                pubsub = pubsub_client.pubsub()
                await pubsub.subscribe(INVALIDATE_CHANNEL)
                poll_timeout = settings.redis_pubsub_poll_timeout_seconds
                while not self._stop_event.is_set():
                    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=poll_timeout)
                    # Reset backoff only after at least one poll completes without transport failure.
                    backoff = _BACKOFF_INITIAL_SECONDS
                    # Normal idle timeout returns None; only genuine transport errors trigger reconnect.
                    if message and isinstance(message.get("data"), str):
                        self.handle_raw_message(message["data"])
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._reconnects += 1
                logger.warning(
                    "cache.pubsub_listener_retry",
                    error_type=type(exc).__name__,
                    backoff_seconds=backoff,
                    reconnect_attempt=self._reconnects,
                )
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                    break
                except TimeoutError:
                    pass
                except asyncio.CancelledError:
                    break
                backoff = min(backoff * 2.0, _BACKOFF_MAX_SECONDS)
            finally:
                if pubsub is not None:
                    with suppress(Exception):
                        await pubsub.unsubscribe(INVALIDATE_CHANNEL)
                    with suppress(Exception):
                        await pubsub.aclose() if hasattr(pubsub, "aclose") else await pubsub.close()
                if pubsub_client is not None:
                    with suppress(Exception):
                        await (
                            pubsub_client.aclose()
                            if hasattr(pubsub_client, "aclose")
                            else pubsub_client.close()
                        )

    def stats(self) -> dict[str, object]:
        return {
            "enabled": settings.cache_pubsub_enabled,
            "running": self.is_running,
            "channel": INVALIDATE_CHANNEL,
            "published_total": self._published,
            "received_total": self._received,
            "reconnects_total": self._reconnects,
            "poll_timeout_seconds": settings.redis_pubsub_poll_timeout_seconds,
            "socket_timeout_seconds": settings.redis_pubsub_socket_timeout_seconds,
        }


invalidation_bus = CacheInvalidationBus()
