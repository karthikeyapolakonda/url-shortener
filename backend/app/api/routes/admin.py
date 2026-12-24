"""Abuse reporting (public rate-limited) and RBAC-protected admin endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError

from ...cache import invalidate_link_cache
from ...middleware.rate_limiter import client_ip, rate_limiter
from ...models import User
from ...monitoring.metrics import ABUSE_REPORTS_TOTAL
from ...repositories.url_repository import URLRepository
from ...schemas import (
    AbuseReportCreate,
    AbuseReportOut,
    AbuseReportResolve,
    AuditLogOut,
    BlockedDomainCreate,
    BlockedDomainOut,
)
from ...utils.privacy import hash_ip
from ..dependencies import get_repository, require_admin

router = APIRouter(tags=["abuse-admin"])


@router.post("/abuse/reports", response_model=AbuseReportOut, status_code=status.HTTP_201_CREATED)
async def submit_abuse_report(
    payload: AbuseReportCreate,
    request: Request,
    repo: URLRepository = Depends(get_repository),
) -> AbuseReportOut:
    await rate_limiter.check("abuse_report", request)
    link = await repo.get_link_by_code(payload.short_code)
    rep = await repo.create_abuse_report(
        link_id=link.id if link else None,
        short_code=payload.short_code,
        reporter_ip_hash=hash_ip(client_ip(request)),
        reason=payload.reason,
    )
    ABUSE_REPORTS_TOTAL.inc()
    return AbuseReportOut.model_validate(rep)


@router.get("/admin/abuse/reports", response_model=list[AbuseReportOut])
async def list_abuse_reports(
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> list[AbuseReportOut]:
    return [AbuseReportOut.model_validate(r) for r in await repo.list_abuse_reports(status_filter, limit)]


@router.patch("/admin/abuse/reports/{report_id}", response_model=AbuseReportOut)
async def resolve_abuse_report(
    report_id: int,
    payload: AbuseReportResolve,
    request: Request,
    admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> AbuseReportOut:
    rep = await repo.resolve_abuse_report(report_id, status=payload.status, resolved_by=admin.id)
    if rep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    if payload.deactivate_link:
        await repo.deactivate_link_by_code(rep.short_code, flag_abuse=True)
        await invalidate_link_cache(rep.short_code)
    await repo.write_audit_log(
        actor_user_id=admin.id,
        action="admin.abuse_report.resolve",
        resource_type="abuse_report",
        resource_id=str(report_id),
        request_id=getattr(request.state, "request_id", None),
    )
    return AbuseReportOut.model_validate(rep)


@router.post("/admin/blocklist", response_model=BlockedDomainOut, status_code=status.HTTP_201_CREATED)
async def add_blocked_domain(
    payload: BlockedDomainCreate,
    request: Request,
    admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> BlockedDomainOut:
    try:
        row = await repo.add_blocked_domain(domain=payload.domain, reason=payload.reason, created_by=admin.id)
    except IntegrityError as exc:
        await repo.db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Domain already blocked") from exc
    await repo.write_audit_log(
        actor_user_id=admin.id,
        action="admin.blocklist.add",
        resource_type="blocked_domain",
        resource_id=payload.domain,
        request_id=getattr(request.state, "request_id", None),
    )
    return BlockedDomainOut.model_validate(row)


@router.get("/admin/blocklist", response_model=list[BlockedDomainOut])
async def list_blocked_domains(
    _admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> list[BlockedDomainOut]:
    return [BlockedDomainOut.model_validate(d) for d in await repo.list_blocked_domains()]


@router.delete("/admin/blocklist/{domain}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_blocked_domain(
    domain: str,
    admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> None:
    deleted = await repo.delete_blocked_domain(domain)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found")
    await repo.write_audit_log(
        actor_user_id=admin.id,
        action="admin.blocklist.remove",
        resource_type="blocked_domain",
        resource_id=domain,
    )


@router.post("/admin/links/{short_code}/deactivate")
async def admin_deactivate_link(
    short_code: str,
    request: Request,
    admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> dict[str, str]:
    ok = await repo.deactivate_link_by_code(short_code, flag_abuse=True)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Link not found")
    await invalidate_link_cache(short_code)
    await repo.write_audit_log(
        actor_user_id=admin.id,
        action="admin.link.deactivate",
        resource_type="link",
        resource_id=short_code,
        request_id=getattr(request.state, "request_id", None),
    )
    return {"status": "deactivated", "short_code": short_code}


@router.get("/admin/audit-logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    limit: int = Query(100, ge=1, le=500),
    _admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> list[AuditLogOut]:
    return [AuditLogOut.model_validate(a) for a in await repo.list_audit_logs(limit)]


@router.get("/admin/analytics/dlq")
async def list_analytics_dlq(
    limit: int = Query(100, ge=1, le=500),
    _admin: User = Depends(require_admin),
    repo: URLRepository = Depends(get_repository),
) -> list[dict[str, Any]]:
    rows = await repo.list_dlq(limit)
    return [
        {
            "id": r.id,
            "event_id": r.event_id,
            "short_code": r.short_code,
            "source_backend": r.source_backend,
            "attempts": r.attempts,
            "last_error": r.last_error,
            "failed_at": r.failed_at.isoformat() if r.failed_at else None,
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        }
        for r in rows
    ]
