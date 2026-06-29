import time
from typing import Any

import redis.asyncio as redis
import structlog

from ..config import settings

logger = structlog.get_logger(__name__)


class InMemoryRedis:
    def __init__(self) -> None:
        self._values: dict[str, Any] = {}
        self._expires_at: dict[str, float] = {}

    def _prune(self, key: str) -> None:
        expires_at = self._expires_at.get(key)
        if expires_at is not None and expires_at <= time.time():
            self._values.pop(key, None)
            self._expires_at.pop(key, None)

    async def get(self, key: str) -> Any:
        self._prune(key)
        return self._values.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None) -> None:
        self._values[key] = value
        if ex is not None:
            self._expires_at[key] = time.time() + ex

    async def delete(self, key: str) -> None:
        self._values.pop(key, None)
        self._expires_at.pop(key, None)

    async def incr(self, key: str) -> int:
        self._prune(key)
        value = int(self._values.get(key) or 0) + 1
        self._values[key] = value
        return value

    async def expire(self, key: str, seconds: int) -> None:
        if key in self._values:
            self._expires_at[key] = time.time() + seconds

    async def ttl(self, key: str) -> int:
        self._prune(key)
        if key not in self._values:
            return -2
        expires_at = self._expires_at.get(key)
        if expires_at is None:
            return -1
        return max(0, int(expires_at - time.time()))

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        self._values.clear()
        self._expires_at.clear()


class RedisGateway:
    def __init__(self) -> None:
        self._client: Any | None = None

    @property
    def client(self) -> Any:
        if self._client is None:
            if settings.redis_url.startswith("memory://"):
                self._client = InMemoryRedis()
            else:
                self._client = redis.from_url(
                    settings.redis_url,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_connect_timeout=settings.redis_connect_timeout_seconds,
                    socket_timeout=settings.redis_socket_timeout_seconds,
                )
        return self._client

    async def get(self, key: str) -> str | None:
        return await self.client.get(key)

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self.client.set(key, value, ex=ttl_seconds)

    async def delete(self, key: str) -> None:
        await self.client.delete(key)

    async def increment(self, key: str, ttl_seconds: int) -> tuple[int, int]:
        count = await self.client.incr(key)
        if count == 1:
            await self.client.expire(key, ttl_seconds)
        ttl = await self.client.ttl(key)
        return int(count), int(ttl if ttl and ttl > 0 else ttl_seconds)

    async def ping(self) -> bool:
        return bool(await self.client.ping())

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()


redis_gateway = RedisGateway()
