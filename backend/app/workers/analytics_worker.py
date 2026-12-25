"""Standalone durable analytics consumer worker (`python -m app.workers.analytics_worker`).

Used in Docker Compose / production so analytics persistence scales independently
from FastAPI HTTP worker processes with graceful SIGTERM draining.
"""

from __future__ import annotations

import asyncio
import signal
from contextlib import suppress

import structlog

from ..cache import redis_cache_gateway, redis_streams_gateway
from ..core.config import settings
from ..core.logging import configure_logging
from ..db.session import close_database
from ..services.analytics_service import analytics_buffer

logger = structlog.get_logger(__name__)


async def run_worker() -> None:
    configure_logging(settings.log_level)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info(
        "analytics_worker.started",
        backend=settings.analytics_backend,
        consumer=settings.analytics_consumer_name,
    )
    try:
        outbox_idle_s = settings.analytics_flush_interval_ms / 1000.0
        while not stop_event.is_set():
            try:
                if settings.analytics_backend == "streams":
                    processed = await analytics_buffer.process_streams_once()
                    with suppress(Exception):
                        processed += await analytics_buffer.drain_outbox_fallback_once()
                    if processed == 0:
                        await asyncio.wait_for(
                            stop_event.wait(),
                            timeout=settings.analytics_flush_interval_ms / 1000.0,
                        )
                else:
                    base_s = settings.analytics_flush_interval_ms / 1000.0
                    max_idle_s = max(base_s, settings.analytics_outbox_idle_max_ms / 1000.0)
                    processed = await analytics_buffer.process_outbox_once()
                    if processed > 0:
                        outbox_idle_s = base_s
                    else:
                        await asyncio.wait_for(stop_event.wait(), timeout=outbox_idle_s)
                        outbox_idle_s = min(max_idle_s, max(base_s, outbox_idle_s) * 2.0)
            except TimeoutError:
                if settings.analytics_backend != "streams":
                    base_s = settings.analytics_flush_interval_ms / 1000.0
                    max_idle_s = max(base_s, settings.analytics_outbox_idle_max_ms / 1000.0)
                    outbox_idle_s = min(max_idle_s, max(base_s, outbox_idle_s) * 2.0)
                continue
            except Exception as exc:
                logger.warning("analytics_worker.iteration_failed", error_type=type(exc).__name__)
                if settings.analytics_backend == "streams":
                    with suppress(Exception):
                        await analytics_buffer.drain_outbox_fallback_once(force=True)
                await asyncio.sleep(0.25)
    finally:
        await analytics_buffer.flush_all()
        await redis_streams_gateway.close()
        await redis_cache_gateway.close()
        await close_database()
        logger.info("analytics_worker.stopped")


if __name__ == "__main__":
    asyncio.run(run_worker())
