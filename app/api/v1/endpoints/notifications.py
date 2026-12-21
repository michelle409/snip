"""
Notifications endpoint — AC19

GET  /notifications               → list unread (and recently read) in-app notifications
POST /notifications/read-all      → mark all as read
GET  /notifications/prefs         → get notification preferences
PUT  /notifications/prefs         → update notification preferences
"""
from datetime import datetime
from typing import List
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user

router = APIRouter()


class PrefUpdate(BaseModel):
    event_type: str
    in_app: bool
    email: bool


@router.get("/notifications")
async def list_notifications(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(models.Notification)
        .filter(models.Notification.user_id == current_user["user_id"])
        .order_by(models.Notification.created_at.desc())
        .limit(50)
    )
    notifications = result.scalars().all()
    return [
        {
            "id": n.id,
            "type": n.type,
            "title": n.title,
            "body": n.body,
            "link": n.link,
            "read": n.read_at is not None,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        }
        for n in notifications
    ]


@router.post("/notifications/read-all")
async def mark_all_read(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(models.Notification).filter(
            models.Notification.user_id == current_user["user_id"],
            models.Notification.read_at.is_(None),
        )
    )
    unread = result.scalars().all()
    now = datetime.utcnow()
    for n in unread:
        n.read_at = now
    await db.commit()
    return {"marked": len(unread)}


@router.get("/notifications/prefs")
async def get_prefs(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(models.NotificationPref).filter(
            models.NotificationPref.user_id == current_user["user_id"]
        )
    )
    prefs = result.scalars().all()
    return [
        {
            "event_type": p.event_type,
            "in_app": p.in_app,
            "email": p.email,
        }
        for p in prefs
    ]


@router.put("/notifications/prefs")
async def update_pref(
    data: PrefUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(models.NotificationPref).filter(
            models.NotificationPref.user_id == current_user["user_id"],
            models.NotificationPref.event_type == data.event_type,
        )
    )
    pref = result.scalars().first()
    if pref:
        pref.in_app = data.in_app
        pref.email = data.email
    else:
        pref = models.NotificationPref(
            user_id=current_user["user_id"],
            event_type=data.event_type,
            in_app=data.in_app,
            email=data.email,
        )
        db.add(pref)
    await db.commit()
    return {"event_type": data.event_type, "in_app": data.in_app, "email": data.email}
