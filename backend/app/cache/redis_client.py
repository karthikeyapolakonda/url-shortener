import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import redis.asyncio as redis
import structlog

from ..core.config import settings
from ..monitoring.metrics import (
    REDIS_CIRCUIT_BREAKER_STATE,
    REDIS_INSTANCE_CIRCUIT_BREAKER_STATE,
    REDIS_INSTANCE_UP,
    REDIS_UP,
)

logger = structlog.get_logger(__name__)

# Atomic compare-and-delete lock release (prevents releasing another replica's lock)
_RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""

# Atomic fixed-window counter: guarantees EXPIRE is always set with INCR in 1 round-trip.
_ATOMIC_INCR_EXPIRE_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

# Atomic cache-fill fence: prevents slow cold DB lookups from resurrecting recently deleted/updated keys.
_SET_IF_UNFENCED_LUA = """
if redis.call('EXISTS', KEYS[2]) == 1 then
  return 0
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""


class InMemoryRedis:
    """Bounded in-memory Redis fallback supporting KV, Lua-like counters, HLL, and Streams."""

    def __init__(self, max_keys: int | None = None) -> None:
        self._max_keys = max_keys or settings.in_memory_redis_max_keys
        self._values: OrderedDict[str, Any] = OrderedDict()
        self._expires_at: dict[str, float] = {}
        self._hll: dict[str, set[str]] = {}
        # Stream state: key -> OrderedDict[entry_id, dict[str, str]]
        self._streams: dict[str, OrderedDict[str, dict[str, str]]] = {}
        self._stream_seq: dict[str, int] = {}
        # Consumer group state: (stream, group) -> {"delivered": set, "pel": dict[id, (consumer, ts_ms, deliveries)]}
        self._groups: dict[tuple[str, str], dict[str, Any]] = {}
        self._op_count = 0

    def _prune_key(self, key: str, now: float | None = None) -> None:
        expires_at = self._expires_at.get(key)
        if expires_at is not None and expires_at <= (now if now is not None else time.monotonic()):
            self._values.pop(key, None)
            self._expires_at.pop(key, None)

    def _maybe_sweep(self) -> None:
        self._op_count += 1
        if self._op_count & 0x3FF == 0:
            now = time.monotonic()
            expired = [k for k, exp in self._expires_at.items() if exp <= now]
            for k in expired:
                self._values.pop(k, None)
                self._expires_at.pop(k, None)

    def _evict_if_full(self) -> None:
        while len(self._values) > self._max_keys:
            oldest_key, _ = self._values.popitem(last=False)
            self._expires_at.pop(oldest_key, None)

    async def get(self, key: str) -> Any:
        self._maybe_sweep()
        self._prune_key(key)
        val = self._values.get(key)
        if val is not None:
            self._values.move_to_end(key)
        return val

    async def set(self, key: str, value: Any, ex: int | None = None, nx: bool = False) -> bool:
        self._maybe_sweep()
        self._prune_key(key)
        if nx and key in self._values:
            return False
        self._values[key] = value
        self._values.move_to_end(key)
        if ex is not None:
            self._expires_at[key] = time.monotonic() + ex
        else:
            self._expires_at.pop(key, None)
        self._evict_if_full()
        return True

    async def set_if_unfenced(self, key: str, fence_key: str, value: Any, ex: int) -> bool:
        self._prune_key(fence_key)
        if fence_key in self._values:
            return False
        await self.set(key, value, ex=ex)
        return True

    async def release_lock(self, key: str, owner: str) -> bool:
        self._prune_key(key)
        if self._values.get(key) == owner:
            await self.delete(key)
            return True
        return False

    async def delete(self, key: str) -> None:
        self._values.pop(key, None)
        self._expires_at.pop(key, None)

    async def exists(self, key: str) -> int:
        self._prune_key(key)
        return 1 if key in self._values else 0

    async def incr(self, key: str) -> int:
        self._maybe_sweep()
        self._prune_key(key)
        value = int(self._values.get(key) or 0) + 1
        self._values[key] = value
        self._values.move_to_end(key)
        self._evict_if_full()
        return value

    async def expire(self, key: str, seconds: int) -> None:
        if key in self._values:
            self._expires_at[key] = time.monotonic() + seconds

    async def ttl(self, key: str) -> int:
        self._prune_key(key)
        if key not in self._values:
            return -2
        expires_at = self._expires_at.get(key)
        if expires_at is None:
            return -1
        return max(0, int(expires_at - time.monotonic()))

    async def increment(self, key: str, ttl_seconds: int) -> tuple[int, int]:
        self._maybe_sweep()
        now = time.monotonic()
        self._prune_key(key, now)
        value = int(self._values.get(key) or 0) + 1
        self._values[key] = value
        self._values.move_to_end(key)
        if value == 1 or key not in self._expires_at:
            self._expires_at[key] = now + ttl_seconds
        self._evict_if_full()
        remaining = max(1, int(self._expires_at[key] - now))
        return value, remaining

    async def pfadd(self, key: str, element: str) -> int:
        bucket = self._hll.setdefault(key, set())
        if element in bucket:
            return 0
        if len(bucket) < 500_000:
            bucket.add(element)
        return 1

    async def pfcount(self, key: str) -> int:
        return len(self._hll.get(key, ()))

    # --- In-process Redis Streams semantics (for local tests/dev only) ---

    async def xadd(self, stream: str, fields: dict[str, str], maxlen: int | None = None) -> str:
        seq = self._stream_seq.get(stream, 0) + 1
        self._stream_seq[stream] = seq
        entry_id = f"{int(time.time() * 1000)}-{seq}"
        od = self._streams.setdefault(stream, OrderedDict())
        od[entry_id] = dict(fields)
        if maxlen is not None:
            while len(od) > maxlen:
                od.popitem(last=False)
        return entry_id

    async def xlen(self, stream: str) -> int:
        return len(self._streams.get(stream, ()))

    async def xgroup_create(self, stream: str, group: str) -> None:
        self._streams.setdefault(stream, OrderedDict())
        self._groups.setdefault((stream, group), {"delivered": set(), "pel": {}})

    async def xreadgroup(
        self,
        stream: str,
        group: str,
        consumer: str,
        count: int = 100,
    ) -> list[tuple[str, dict[str, str]]]:
        await self.xgroup_create(stream, group)
        od = self._streams[stream]
        grp = self._groups[(stream, group)]
        delivered: set[str] = grp["delivered"]
        pel: dict[str, tuple[str, float, int]] = grp["pel"]
        now_ms = time.monotonic() * 1000.0
        out: list[tuple[str, dict[str, str]]] = []
        for entry_id, fields in od.items():
            if entry_id in delivered:
                continue
            delivered.add(entry_id)
            pel[entry_id] = (consumer, now_ms, 1)
            out.append((entry_id, dict(fields)))
            if len(out) >= count:
                break
        return out

    async def xack(self, stream: str, group: str, entry_ids: list[str]) -> int:
        grp = self._groups.get((stream, group))
        if grp is None:
            return 0
        pel: dict[str, tuple[str, float, int]] = grp["pel"]
        acked = 0
        for eid in entry_ids:
            if pel.pop(eid, None) is not None:
                acked += 1
        return acked

    async def xautoclaim(
        self,
        stream: str,
        group: str,
        consumer: str,
        min_idle_ms: int,
        count: int = 100,
    ) -> list[tuple[str, dict[str, str]]]:
        grp = self._groups.get((stream, group))
        if grp is None:
            return []
        od = self._streams.get(stream, OrderedDict())
        pel: dict[str, tuple[str, float, int]] = grp["pel"]
        now_ms = time.monotonic() * 1000.0
        claimed: list[tuple[str, dict[str, str]]] = []
        for eid, (_prev_consumer, ts_ms, deliveries) in list(pel.items()):
            if now_ms - ts_ms >= min_idle_ms:
                fields = od.get(eid)
                if fields is None:
                    pel.pop(eid, None)
                    continue
                pel[eid] = (consumer, now_ms, deliveries + 1)
                claimed.append((eid, dict(fields)))
                if len(claimed) >= count:
                    break
        return claimed

    async def xpending_count(self, stream: str, group: str) -> int:
        grp = self._groups.get((stream, group))
        if grp is None:
            return 0
        return len(grp["pel"])

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        self._values.clear()
        self._expires_at.clear()
        self._hll.clear()
        self._streams.clear()
        self._groups.clear()
        self._stream_seq.clear()


class _CircuitBreaker:
    """Fails fast when Redis is unreachable to avoid cascading timeout stalls."""

    CLOSED = 0
    OPEN = 1
    HALF_OPEN = 2

    def __init__(self, threshold: int, cooldown_seconds: float, name: str = "cache") -> None:
        self.name = name
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self._failures = 0
        self._opened_at: float | None = None
        self._state = self.CLOSED
        self._set_state_metrics(self._state)

    def _set_state_metrics(self, state: int) -> None:
        REDIS_INSTANCE_CIRCUIT_BREAKER_STATE.labels(self.name).set(state)
        if self.name == "cache":
            REDIS_CIRCUIT_BREAKER_STATE.set(state)

    def _set_up_metric(self, up: int) -> None:
        REDIS_INSTANCE_UP.labels(self.name).set(up)
        if self.name == "cache":
            REDIS_UP.set(up)

    @property
    def state_name(self) -> str:
        return {0: "closed", 1: "open", 2: "half_open"}[self._state]

    def allow_request(self) -> bool:
        if self._state == self.CLOSED:
            return True
        if self._state == self.OPEN:
            assert self._opened_at is not None
            if time.monotonic() - self._opened_at >= self.cooldown_seconds:
                self._state = self.HALF_OPEN
                self._set_state_metrics(self._state)
                return True
            return False
        return True

    def record_success(self) -> None:
        self._set_up_metric(1)
        if self._failures or self._state != self.CLOSED:
            self._failures = 0
            self._opened_at = None
            self._state = self.CLOSED
            self._set_state_metrics(self._state)

    def record_failure(self) -> None:
        self._set_up_metric(0)
        self._failures += 1
        if self._state == self.HALF_OPEN or self._failures >= self.threshold:
            self._opened_at = time.monotonic()
            self._state = self.OPEN
            self._set_state_metrics(self._state)


class RedisUnavailableError(RuntimeError):
    """Raised immediately when Redis is disabled or the circuit breaker is open."""


class RedisGateway:
    def __init__(self, url_getter: Callable[[], str] | None = None, name: str = "cache") -> None:
        self._url_getter = url_getter or (lambda: settings.redis_url)
        self.name = name
        self._client: Any | None = None
        self._pool: redis.ConnectionPool | None = None
        self._incr_script: Any | None = None
        self._release_lock_script: Any | None = None
        self._set_if_unfenced_script: Any | None = None
        self._breaker = _CircuitBreaker(
            threshold=settings.redis_circuit_breaker_threshold,
            cooldown_seconds=settings.redis_circuit_breaker_cooldown_seconds,
            name=self.name,
        )

    @property
    def url(self) -> str:
        return self._url_getter()

    @property
    def is_memory(self) -> bool:
        return self.url.startswith("memory://")

    @property
    def mode(self) -> str:
        if not settings.redis_enabled:
            return "disabled"
        return "memory" if self.is_memory else "redis"

    @property
    def circuit_state(self) -> str:
        return self._breaker.state_name

    @property
    def client(self) -> Any:
        if not settings.redis_enabled:
            raise RedisUnavailableError("Redis is disabled")
        if self._client is None:
            if self.is_memory:
                self._client = InMemoryRedis(max_keys=settings.in_memory_redis_max_keys)
                self._incr_script = None
            else:
                self._pool = redis.BlockingConnectionPool.from_url(
                    self.url,
                    encoding="utf-8",
                    decode_responses=True,
                    max_connections=settings.redis_max_connections,
                    # Queue burst callers cleanly instead of raising MaxConnectionsError past max_connections
                    timeout=max(2.0, settings.redis_socket_timeout_seconds * 2),
                    socket_connect_timeout=settings.redis_connect_timeout_seconds,
                    socket_timeout=settings.redis_socket_timeout_seconds,
                    health_check_interval=30,
                )
                self._client = redis.Redis(connection_pool=self._pool)
                self._incr_script = self._client.register_script(_ATOMIC_INCR_EXPIRE_LUA)
                self._release_lock_script = self._client.register_script(_RELEASE_LOCK_LUA)
                self._set_if_unfenced_script = self._client.register_script(_SET_IF_UNFENCED_LUA)
        return self._client

    def create_pubsub_client(self) -> Any | None:
        """Create a dedicated Redis client for long-lived Pub/Sub subscriptions.

        Uses a socket_timeout strictly greater than the get_message poll timeout
        so normal idle polls return None without raising spurious TimeoutErrors.
        """
        if not settings.redis_enabled or self.is_memory:
            return None
        return redis.Redis.from_url(
            self.url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=settings.redis_connect_timeout_seconds,
            socket_timeout=settings.redis_pubsub_socket_timeout_seconds,
            health_check_interval=30,
        )

    def _ensure_available(self) -> None:
        if not settings.redis_enabled:
            raise RedisUnavailableError("Redis is disabled")
        if not self._breaker.allow_request():
            raise RedisUnavailableError("Redis circuit breaker is open")

    async def get(self, key: str) -> Any:
        self._ensure_available()
        try:
            value = await self.client.get(key)
            self._breaker.record_success()
            return value
        except Exception:
            self._breaker.record_failure()
            raise

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        self._ensure_available()
        try:
            await self.client.set(key, value, ex=ttl_seconds)
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def set_if_unfenced(self, key: str, fence_key: str, value: Any, ttl_seconds: int) -> bool:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                written = await client.set_if_unfenced(key, fence_key, value, ex=ttl_seconds)
            elif self._set_if_unfenced_script is not None:
                written = bool(await self._set_if_unfenced_script(keys=[key, fence_key], args=[value, ttl_seconds]))
            else:
                written = False
            self._breaker.record_success()
            return bool(written)
        except Exception:
            self._breaker.record_failure()
            raise

    async def delete_and_fence(self, key: str, fence_key: str, fence_ttl_seconds: int = 15) -> None:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                await client.delete(key)
                await client.set(fence_key, "1", ex=fence_ttl_seconds)
            else:
                async with client.pipeline(transaction=True) as pipe:
                    pipe.delete(key)
                    pipe.set(fence_key, "1", ex=fence_ttl_seconds)
                    await pipe.execute()
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def delete_many_and_fence(self, pairs: list[tuple[str, str]], fence_ttl_seconds: int = 15) -> None:
        if not pairs:
            return
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                for key, fence_key in pairs:
                    await client.delete(key)
                    await client.set(fence_key, "1", ex=fence_ttl_seconds)
            else:
                async with client.pipeline(transaction=True) as pipe:
                    pipe.delete(*(k for k, _ in pairs))
                    for _, fence_key in pairs:
                        pipe.set(fence_key, "1", ex=fence_ttl_seconds)
                    await pipe.execute()
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def exists(self, key: str) -> bool:
        self._ensure_available()
        try:
            found = bool(await self.client.exists(key))
            self._breaker.record_success()
            return found
        except Exception:
            self._breaker.record_failure()
            raise

    async def set_many(self, items: list[tuple[str, Any, int]]) -> None:
        if not items:
            return
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                for key, value, ttl in items:
                    await client.set(key, value, ex=ttl)
            else:
                async with client.pipeline(transaction=False) as pipe:
                    for key, value, ttl in items:
                        pipe.set(key, value, ex=ttl)
                    await pipe.execute()
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def acquire_lock(self, key: str, owner: str, ttl_seconds: int) -> bool:
        self._ensure_available()
        try:
            acquired = await self.client.set(key, owner, ex=ttl_seconds, nx=True)
            self._breaker.record_success()
            return bool(acquired)
        except Exception:
            self._breaker.record_failure()
            raise

    async def release_lock(self, key: str, owner: str) -> bool:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                released = await client.release_lock(key, owner)
            elif self._release_lock_script is not None:
                released = bool(await self._release_lock_script(keys=[key], args=[owner]))
            else:
                released = False
            self._breaker.record_success()
            return bool(released)
        except Exception:
            self._breaker.record_failure()
            raise

    async def publish(self, channel: str, message: str) -> int:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                return 0
            count = int(await client.publish(channel, message))
            self._breaker.record_success()
            return count
        except Exception:
            self._breaker.record_failure()
            raise

    async def delete(self, key: str) -> None:
        self._ensure_available()
        try:
            await self.client.delete(key)
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def delete_many(self, keys: list[str]) -> None:
        if not keys:
            return
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                for key in keys:
                    await client.delete(key)
            else:
                await client.delete(*keys)
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def increment(self, key: str, ttl_seconds: int) -> tuple[int, int]:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                count, ttl = await client.increment(key, ttl_seconds)
            elif self._incr_script is not None:
                count, ttl = await self._incr_script(keys=[key], args=[ttl_seconds])
            else:
                count = await client.incr(key)
                if count == 1:
                    await client.expire(key, ttl_seconds)
                ttl = await client.ttl(key)
            self._breaker.record_success()
            return int(count), int(ttl if ttl and ttl > 0 else ttl_seconds)
        except Exception:
            self._breaker.record_failure()
            raise

    async def pfadd(self, key: str, element: str) -> None:
        self._ensure_available()
        try:
            await self.client.pfadd(key, element)
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()

    async def pfcount(self, key: str) -> int:
        self._ensure_available()
        try:
            count = int(await self.client.pfcount(key))
            self._breaker.record_success()
            return count
        except Exception:
            self._breaker.record_failure()
            return 0

    # --- Redis Streams helpers (real Redis 7 + InMemoryRedis emulator) ---

    async def xadd(self, stream: str, fields: dict[str, str], maxlen: int | None = None) -> str:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                eid = await client.xadd(stream, fields, maxlen=maxlen)
            else:
                eid = await client.xadd(stream, fields, maxlen=maxlen, approximate=True)
            self._breaker.record_success()
            return str(eid)
        except Exception:
            self._breaker.record_failure()
            raise

    async def xgroup_create(self, stream: str, group: str) -> None:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                await client.xgroup_create(stream, group)
            else:
                try:
                    await client.xgroup_create(stream, group, id="0", mkstream=True)
                except Exception as exc:
                    if "BUSYGROUP" not in str(exc):
                        raise
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            raise

    async def xreadgroup(
        self,
        stream: str,
        group: str,
        consumer: str,
        count: int = 500,
        block_ms: int = 200,
    ) -> list[tuple[str, dict[str, str]]]:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                res = await client.xreadgroup(stream, group, consumer, count=count)
            else:
                raw = await client.xreadgroup(
                    groupname=group,
                    consumername=consumer,
                    streams={stream: ">"},
                    count=count,
                    block=block_ms,
                )
                res = []
                for _sname, messages in raw or []:
                    for eid, flds in messages:
                        res.append((str(eid), dict(flds)))
            self._breaker.record_success()
            return res
        except Exception:
            self._breaker.record_failure()
            raise

    async def xack(self, stream: str, group: str, entry_ids: list[str]) -> int:
        if not entry_ids:
            return 0
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                n = await client.xack(stream, group, entry_ids)
            else:
                n = await client.xack(stream, group, *entry_ids)
            self._breaker.record_success()
            return int(n)
        except Exception:
            self._breaker.record_failure()
            raise

    async def xautoclaim(
        self,
        stream: str,
        group: str,
        consumer: str,
        min_idle_ms: int,
        count: int = 500,
    ) -> list[tuple[str, dict[str, str]]]:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                res = await client.xautoclaim(stream, group, consumer, min_idle_ms=min_idle_ms, count=count)
            else:
                _next_id, messages, _deleted = await client.xautoclaim(
                    name=stream,
                    groupname=group,
                    consumername=consumer,
                    min_idle_time=min_idle_ms,
                    start_id="0-0",
                    count=count,
                )
                res = [(str(eid), dict(flds)) for eid, flds in (messages or []) if flds]
            self._breaker.record_success()
            return res
        except Exception:
            self._breaker.record_failure()
            raise

    async def xlen(self, stream: str) -> int:
        self._ensure_available()
        try:
            n = int(await self.client.xlen(stream))
            self._breaker.record_success()
            return n
        except Exception:
            self._breaker.record_failure()
            return 0

    async def xpending_count(self, stream: str, group: str) -> int:
        self._ensure_available()
        try:
            client = self.client
            if isinstance(client, InMemoryRedis):
                n = await client.xpending_count(stream, group)
            else:
                summary = await client.xpending(stream, group)
                n = int(summary.get("pending", 0) if isinstance(summary, dict) else (summary[0] if summary else 0))
            self._breaker.record_success()
            return n
        except Exception:
            self._breaker.record_failure()
            return 0

    async def ping(self) -> bool:
        if not settings.redis_enabled:
            self._breaker._set_up_metric(0)
            return False
        try:
            result = bool(await self.client.ping())
            if result:
                self._breaker.record_success()
            else:
                self._breaker._set_up_metric(0)
            return result
        except Exception:
            self._breaker.record_failure()
            raise

    def reset_for_tests(self) -> None:
        self._client = None
        self._pool = None
        self._incr_script = None
        self._release_lock_script = None
        self._set_if_unfenced_script = None
        self._breaker = _CircuitBreaker(
            threshold=settings.redis_circuit_breaker_threshold,
            cooldown_seconds=settings.redis_circuit_breaker_cooldown_seconds,
            name=self.name,
        )
        self._breaker._set_up_metric(1 if settings.redis_enabled else 0)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose() if hasattr(self._client, "aclose") else await self._client.close()
            self._client = None
        if self._pool is not None:
            await self._pool.disconnect()
            self._pool = None
        self._incr_script = None
        self._release_lock_script = None
        self._set_if_unfenced_script = None


redis_cache_gateway = RedisGateway(lambda: settings.effective_redis_cache_url, name="cache")
redis_streams_gateway = RedisGateway(lambda: settings.effective_redis_streams_url, name="streams")
# Backward-compatible alias for cache, rate limiting, Pub/Sub, auth revocation, and locks.
redis_gateway = redis_cache_gateway
