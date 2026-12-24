"""Standalone expiration + outbox-retention worker (`python -m app.workers.cleanup_worker`)."""

from __future__ import annotations

import asyncio
import signal

import structlog

from ..cache import redis_cache_gateway, redis_streams_gateway
from ..core.config import settings
from ..core.logging import configure_logging
from ..db.session import close_database
from ..services.analytics_service import analytics_buffer
from .expiration_worker import expiration_worker

logger = structlog.get_logger(__name__)


async def run_cleanup() -> None:
    configure_logging(settings.log_level)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("cleanup_worker.started", interval_s=settings.expiration_cleanup_interval_seconds)
    try:
        while not stop_event.is_set():
            await expiration_worker.run_once()
            try:
                deleted = await analytics_buffer.cleanup_processed_outbox()
                if deleted:
                    logger.info("cleanup_worker.outbox_pruned", deleted=deleted)
            except Exception as exc:
                logger.warning("cleanup_worker.outbox_prune_failed", error_type=type(exc).__name__)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=settings.expiration_cleanup_interval_seconds)
            except TimeoutError:
                continue
    finally:
        await redis_cache_gateway.close()
        await redis_streams_gateway.close()
        await close_database()
        logger.info("cleanup_worker.stopped")


if __name__ == "__main__":
    asyncio.run(run_cleanup())
