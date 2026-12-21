"""
Admin emails endpoint — AC20

GET  /admin/emails          → list email_log (admin only)
POST /admin/emails/{id}/retry → re-queue a failed email (admin only)
"""
import uuid
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....services.rabbitmq import publish

router = APIRouter()


def _require_admin(current_user: dict) -> None:
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")


@router.get("/admin/emails")
async def list_emails(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(current_user)
    result = await db.execute(
        select(models.EmailLog).order_by(models.EmailLog.created_at.desc()).limit(200)
    )
    logs = result.scalars().all()
    return [
        {
            "id": log.id,
            "event_id": log.event_id,
            "to": log.to,
            "template": log.template,
            "priority": log.priority,
            "attempt": log.attempt,
            "status": log.status,
            "last_response": log.last_response,
            "sent_at": log.sent_at.isoformat() if log.sent_at else None,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
        for log in logs
    ]


@router.post("/admin/emails/{email_id}/retry")
async def retry_email(
    email_id: int,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _require_admin(current_user)

    result = await db.execute(
        select(models.EmailLog).filter(models.EmailLog.id == email_id)
    )
    log = result.scalars().first()
    if not log:
        raise HTTPException(status_code=404, detail="Email log not found")
    if log.status == "sent":
        raise HTTPException(status_code=400, detail="Email already sent")

    # Re-publish with same event_id; email_worker will re-attempt since status != 'sent'
    log.status = "retrying"
    log.attempt = (log.attempt or 1) + 1
    await db.commit()

    await publish(
        "",
        "email.send",
        {
            "to_email": log.to,
            "subject": log.template,
            "body": f"(Admin retry of email #{email_id})",
            "html": None,
        },
        attempt=log.attempt,
    )

    return {"message": f"Email #{email_id} re-queued", "attempt": log.attempt}
