import asyncio
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status

from ...cache import get_cache_stats, redis_cache_gateway, redis_streams_gateway
from ...core.config import settings
from ...db.session import check_database, check_read_database, get_pool_stats, has_read_replica
from ...monitoring.metrics import get_db_query_counts
from ...schemas import HealthCheck
from ...services.analytics_service import analytics_buffer
from ...workers.expiration_worker import expiration_worker

router = APIRouter(tags=["health"])

_STARTED_AT = time.monotonic()


async def _check_db() -> str:
    try:
        await asyncio.wait_for(check_database(), timeout=2.0)
        return "ok"
    except Exception:
        return "error"


async def _check_read_db() -> str:
    if not has_read_replica():
        return "primary"
    try:
        await asyncio.wait_for(check_read_database(), timeout=2.0)
        return "ok"
    except Exception:
        return "error"


async def _check_redis_instance(gateway: Any) -> str:
    if not settings.redis_enabled:
        return "disabled"
    try:
        ok = await asyncio.wait_for(gateway.ping(), timeout=1.5)
        return "ok" if ok else "error"
    except Exception:
        return "error"


@router.get("/health/live", response_model=HealthCheck)
async def live() -> HealthCheck:
    return HealthCheck(status="ok", checks={"application": "ok"})


async def _check_redis_streams_standalone() -> str | None:
    if not settings.redis_enabled:
        return "disabled"
    if settings.analytics_backend != "streams":
        return "not_used"
    if settings.effective_redis_streams_url == settings.effective_redis_cache_url:
        return None
    return await _check_redis_instance(redis_streams_gateway)


@router.get("/health/ready", response_model=HealthCheck)
async def ready(response: Response) -> HealthCheck:
    db_status, read_db_status, redis_cache_status, streams_opt = await asyncio.gather(
        _check_db(),
        _check_read_db(),
        _check_redis_instance(redis_cache_gateway),
        _check_redis_streams_standalone(),
    )
    redis_streams_status = redis_cache_status if streams_opt is None else streams_opt
    checks: dict[str, str] = {
        "database": db_status,
        "read_replica": read_db_status,
        "redis": redis_cache_status,
        "redis_cache": redis_cache_status,
        "redis_streams": redis_streams_status,
        "analytics": (
            "ok"
            if (
                not settings.analytics_enabled
                or not settings.analytics_worker_in_process
                or analytics_buffer.is_running
            )
            else "stopped"
        ),
        "expiration_worker": (
            "ok" if (not settings.expiration_worker_enabled or expiration_worker.is_running) else "stopped"
        ),
    }

    streams_degraded = settings.analytics_backend == "streams" and redis_streams_status == "error"
    if db_status != "ok" or redis_cache_status == "error" or streams_degraded:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthCheck(status="degraded", checks=checks)

    return HealthCheck(status="ok", checks=checks)


@router.get("/health", response_model=HealthCheck)
async def health(response: Response) -> HealthCheck:
    return await ready(response)


@router.head("/health", include_in_schema=False)
async def health_head() -> Response:
    return Response(status_code=200)


@router.get("/api/ops/stats", tags=["ops"])
async def ops_stats() -> dict[str, Any]:
    """Non-sensitive runtime telemetry snapshot (no secrets, DSNs, or hostnames)."""
    if not settings.ops_stats_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return {
        "version": settings.api_version,
        "uptime_seconds": round(time.monotonic() - _STARTED_AT, 2),
        "fast_redirect_enabled": settings.fast_redirect_enabled,
        "read_replica_enabled": has_read_replica(),
        "database_pool": get_pool_stats(),
        "database_queries": get_db_query_counts(),
        "redis": {
            "mode": redis_cache_gateway.mode,
            "circuit_breaker_state": redis_cache_gateway.circuit_state,
        },
        "redis_cache": {
            "mode": redis_cache_gateway.mode,
            "circuit_breaker_state": redis_cache_gateway.circuit_state,
        },
        "redis_streams": {
            "mode": redis_streams_gateway.mode,
            "circuit_breaker_state": redis_streams_gateway.circuit_state,
        },
        "cache": get_cache_stats(),
        "analytics": analytics_buffer.stats(),
        "expiration_worker": expiration_worker.stats(),
    }
