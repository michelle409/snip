"""
Reports endpoint — AC17, AC18, AC23

POST /reports → queued (idempotent via Idempotency-Key header)
GET  /reports → list my reports
GET  /reports/{id}/download → download CSV (410 if expired)
POST /reports/{id}/retry → re-queue a failed report (AC18)
"""
from datetime import datetime
from typing import Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends, Header
from pydantic import BaseModel
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....core.permissions import require_workspace_access
from ....core.idempotency import check_idempotency, save_idempotency
from ....services.rabbitmq import publish

router = APIRouter()


class ReportRequest(BaseModel):
    workspace_id: int
    date_range: str  # "2026-12-01,2026-12-18"
    format: str = "csv"


@router.post("/reports", status_code=202)
async def create_report(
    data: ReportRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    cached = await check_idempotency(db, idempotency_key, current_user["user_id"], "POST /reports")
    if cached is not None:
        return cached

    await require_workspace_access(db, current_user, data.workspace_id)

    report = models.Report(
        company_id=current_user["tenant_id"],
        requested_by=current_user["user_id"],
        workspace_id=data.workspace_id,
        date_range=data.date_range,
        format=data.format,
        status="queued",
        attempt=1,
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)

    event_id = await publish("", "reports.build", {
        "report_id": report.id,
        "workspace_id": data.workspace_id,
        "date_range": data.date_range,
        "format": data.format,
        "requested_by": current_user["user_id"],
    })

    report.event_id = event_id
    await db.commit()

    response = {
        "report_id": report.id,
        "status": "queued",
        "message": "Report queued — you'll be notified when it's ready",
    }
    await save_idempotency(db, idempotency_key, current_user["user_id"], "POST /reports", response)
    return response


@router.get("/reports")
async def list_reports(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(models.Report)
        .filter(models.Report.requested_by == current_user["user_id"])
        .order_by(models.Report.created_at.desc())
    )
    reports = result.scalars().all()

    return [
        {
            "id": r.id,
            "workspace_id": r.workspace_id,
            "date_range": r.date_range,
            "format": r.format,
            "status": r.status,
            "progress": r.progress,
            "file_url": f"/reports/{r.id}/download" if r.status == "ready" else None,
            "error": r.error,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in reports
    ]


@router.get("/reports/{report_id}/download")
async def download_report(
    report_id: int,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(models.Report).filter(
            models.Report.id == report_id,
            models.Report.requested_by == current_user["user_id"],
        )
    )
    report = result.scalar_one_or_none()

    if not report:
        raise HTTPException(status_code=404, detail="Report not found")

    if report.status != "ready":
        raise HTTPException(status_code=400, detail=f"Report is {report.status}")

    if report.expires_at and report.expires_at < datetime.utcnow():
        raise HTTPException(status_code=410, detail="Download link expired")

    if not report.file_url:
        raise HTTPException(status_code=500, detail="Report file missing")

    from fastapi.responses import FileResponse
    return FileResponse(report.file_url, filename=f"report_{report.id}.{report.format}")


@router.post("/reports/{report_id}/retry", status_code=202)
async def retry_report(
    report_id: int,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Re-queue a failed report (AC18)."""
    result = await db.execute(
        select(models.Report).filter(
            models.Report.id == report_id,
            models.Report.requested_by == current_user["user_id"],
        )
    )
    report = result.scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    if report.status != "failed":
        raise HTTPException(
            status_code=400,
            detail=f"Report is {report.status}, can only retry failed reports",
        )

    report.status = "queued"
    report.error = None
    report.attempt = 1
    await db.commit()

    event_id = await publish(
        "",
        "reports.build",
        {
            "report_id": report.id,
            "workspace_id": report.workspace_id,
            "date_range": report.date_range,
            "format": report.format,
            "requested_by": current_user["user_id"],
        },
        attempt=1,
    )
    report.event_id = event_id
    await db.commit()

    return {
        "report_id": report.id,
        "status": "queued",
        "message": "Report re-queued for processing",
    }
