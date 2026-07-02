from fastapi import APIRouter, Response, status

from ..database import check_database
from ..schemas import HealthCheck
from ..services.redis_client import redis_gateway

router = APIRouter(tags=["health"])


@router.get("/health/live", response_model=HealthCheck)
async def live() -> HealthCheck:
    return HealthCheck(status="ok", checks={"application": "ok"})


@router.get("/health/ready", response_model=HealthCheck)
async def ready(response: Response) -> HealthCheck:
    checks: dict[str, str] = {}

    try:
        await check_database()
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"

    try:
        await redis_gateway.ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "error"

    if any(value != "ok" for value in checks.values()):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthCheck(status="degraded", checks=checks)

    return HealthCheck(status="ok", checks=checks)


@router.get("/health", response_model=HealthCheck)
async def health(response: Response) -> HealthCheck:
    return await ready(response)

from fastapi.responses import Response

@router.head("/health", include_in_schema=False)
async def health_head():
    return Response(status_code=200)