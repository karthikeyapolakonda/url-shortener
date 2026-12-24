"""Idempotent, batched background expiration cleanup worker with distributed leader election.

Uses a Redis lease lock (`SET NX EX` + atomic Lua release) so only one replica
in a multi-node cluster executes expiration sweeps per cycle, preventing redundant
DB scans and lock contention. Falls back gracefully in single-node/memory mode.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Any
from uuid import uuid4

import structlog

from ..cache import RedisUnavailableError, invalidate_link_caches, redis_cache_gateway
from ..core.config import settings
from ..db.session import AsyncSessionLocal
from ..monitoring.metrics import EXPIRATION_WORKER_RUNS_TOTAL, EXPIRED_LINKS_CLEANED_TOTAL
from ..repositories.url_repository import URLRepository

logger = structlog.get_logger(__name__)

LEADER_LOCK_KEY = "lock:v1:expiration_worker"


class ExpirationCleanupWorker:
    def __init__(self) -> None:
        self._owner_id = uuid4().hex
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._runs_total = 0
        self._skipped_not_leader = 0
        self._cleaned_total = 0
        self._errors_total = 0

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not settings.expiration_worker_enabled:
            return
        if self._task is None or self._task.done():
            self._stop_event = asyncio.Event()
            self._task = asyncio.create_task(self._run_loop(), name="expiration-cleanup-worker")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._stop_event.set()
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    async def _try_acquire_leader(self) -> bool:
        if not settings.redis_enabled or redis_cache_gateway.is_memory:
            return True
        try:
            return await redis_cache_gateway.acquire_lock(
                LEADER_LOCK_KEY,
                self._owner_id,
                settings.expiration_lock_ttl_seconds,
            )
        except RedisUnavailableError:
            # Allow cleanup to proceed if Redis is down so expired URLs still get deactivated
            return True
        except Exception as exc:
            logger.warning("expiration_worker.lock_acquire_failed", error_type=type(exc).__name__)
            return False

    async def _release_leader(self) -> None:
        if not settings.redis_enabled or redis_cache_gateway.is_memory:
            return
        with suppress(Exception):
            await redis_cache_gateway.release_lock(LEADER_LOCK_KEY, self._owner_id)

    async def run_once(self) -> int:
        """Acquire cluster leader lock (when using Redis) and run bounded cleanup batches."""
        if not await self._try_acquire_leader():
            self._skipped_not_leader += 1
            return 0

        total_cleaned = 0
        max_batches_per_cycle = 10
        batch_size = settings.expiration_batch_size
        hard_delete = settings.expiration_hard_delete

        self._runs_total += 1
        EXPIRATION_WORKER_RUNS_TOTAL.inc()

        try:
            for _ in range(max_batches_per_cycle):
                async with AsyncSessionLocal() as db:
                    repo = URLRepository(db)
                    codes = await repo.cleanup_expired_batch(
                        batch_size=batch_size,
                        hard_delete=hard_delete,
                    )
                if not codes:
                    break
                await invalidate_link_caches(codes)
                count = len(codes)
                total_cleaned += count
                self._cleaned_total += count
                EXPIRED_LINKS_CLEANED_TOTAL.inc(count)
                if count < batch_size:
                    break
        except Exception as exc:
            self._errors_total += 1
            logger.warning("expiration_worker.cycle_failed", error_type=type(exc).__name__)
        finally:
            await self._release_leader()
        return total_cleaned

    async def _run_loop(self) -> None:
        interval = settings.expiration_cleanup_interval_seconds
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
                break
            except TimeoutError:
                await self.run_once()
            except asyncio.CancelledError:
                break

    def stats(self) -> dict[str, Any]:
        return {
            "enabled": settings.expiration_worker_enabled,
            "running": self.is_running,
            "interval_seconds": settings.expiration_cleanup_interval_seconds,
            "batch_size": settings.expiration_batch_size,
            "hard_delete": settings.expiration_hard_delete,
            "leader_lock_key": LEADER_LOCK_KEY,
            "runs_total": self._runs_total,
            "skipped_not_leader": self._skipped_not_leader,
            "cleaned_total": self._cleaned_total,
            "errors_total": self._errors_total,
        }

    def reset_for_tests(self) -> None:
        self._runs_total = 0
        self._skipped_not_leader = 0
        self._cleaned_total = 0
        self._errors_total = 0


expiration_worker = ExpirationCleanupWorker()
