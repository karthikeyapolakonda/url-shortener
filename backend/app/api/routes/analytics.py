import csv
import io
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response

from ...models import User
from ...schemas import AnalyticsBreakdownOut, AnalyticsSummaryOut, PopularLinkOut, TimeSeriesPoint
from ...services.analytics_service import AnalyticsService, analytics_buffer
from ...utils.privacy import sanitize_csv_cell
from ..dependencies import get_analytics_service, get_current_user, require_admin
from ..dependencies.auth import enforce_api_key_scope

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/summary", response_model=AnalyticsSummaryOut)
async def get_analytics_summary(
    request: Request,
    top_limit: int = Query(5, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    service: AnalyticsService = Depends(get_analytics_service),
) -> AnalyticsSummaryOut:
    enforce_api_key_scope(request, "analytics:read")
    return await service.get_summary(current_user.id, top_limit=top_limit)


@router.get("/popular", response_model=list[PopularLinkOut])
async def get_popular_links(
    request: Request,
    limit: int = Query(10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    service: AnalyticsService = Depends(get_analytics_service),
) -> list[PopularLinkOut]:
    enforce_api_key_scope(request, "analytics:read")
    return await service.get_popular_links(current_user.id, limit=limit)


@router.get("/timeseries", response_model=list[TimeSeriesPoint])
async def get_timeseries(
    request: Request,
    short_code: str | None = Query(None, max_length=32),
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    granularity: str = Query("hour", pattern="^(hour|day)$"),
    current_user: User = Depends(get_current_user),
    service: AnalyticsService = Depends(get_analytics_service),
) -> list[TimeSeriesPoint]:
    enforce_api_key_scope(request, "analytics:read")
    rows = await service.repo.get_timeseries(
        current_user.id,
        short_code=short_code,
        start=start,
        end=end,
        granularity=granularity,
    )
    return [TimeSeriesPoint(**r) for r in rows]


@router.get("/breakdown", response_model=AnalyticsBreakdownOut)
async def get_breakdown(
    request: Request,
    short_code: str | None = Query(None, max_length=32),
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    limit: int = Query(10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    service: AnalyticsService = Depends(get_analytics_service),
) -> AnalyticsBreakdownOut:
    enforce_api_key_scope(request, "analytics:read")
    data = await service.repo.get_breakdown(
        current_user.id,
        short_code=short_code,
        start=start,
        end=end,
        limit=limit,
    )
    return AnalyticsBreakdownOut(**data)


@router.get("/export")
async def export_analytics_csv(
    request: Request,
    current_user: User = Depends(get_current_user),
    service: AnalyticsService = Depends(get_analytics_service),
) -> Response:
    enforce_api_key_scope(request, "analytics:read")
    rows = await service.repo.get_export_rows(current_user.id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["short_code", "original_url", "title", "tags", "clicks", "is_active", "created_at", "expires_at"])
    for link in rows:
        writer.writerow(
            [
                sanitize_csv_cell(link.short_code),
                sanitize_csv_cell(link.original_url),
                sanitize_csv_cell(link.title),
                sanitize_csv_cell(link.tags),
                link.clicks,
                link.is_active,
                link.created_at.isoformat() if link.created_at else "",
                link.expires_at.isoformat() if link.expires_at else "",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="url_analytics.csv"'},
    )


@router.get("/pipeline/reconciliation")
async def get_pipeline_reconciliation(
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    return await analytics_buffer.reconciliation()
