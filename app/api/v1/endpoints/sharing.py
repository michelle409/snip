from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....core.permissions import require_workspace_access
from ....schemas import ShareLinkRequest
from ....services.rabbitmq import publish
from .links import get_link_or_404, can_edit

router = APIRouter()


@router.post("/links/{link_id}/shares")
async def share_link(link_id: int, data: ShareLinkRequest, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    workspace, role = await require_workspace_access(db, current_user, link.workspace_id)
    if not can_edit(role, link, current_user):
        raise HTTPException(status_code=403, detail="You can only share links you own")

    result = await db.execute(
        select(models.User).filter(
            models.User.email == data.user_email, models.User.tenant_id == current_user["tenant_id"]
        )
    )
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="No user with that email in your company")
    if target.status != "active":
        raise HTTPException(status_code=422, detail="This person hasn't accepted their invite yet — ask an admin to resend it")

    expires_at = datetime.now(timezone.utc) + timedelta(days=data.expires_in_days) if data.expires_in_days else None

    result2 = await db.execute(
        select(models.LinkShare).filter(
            models.LinkShare.link_id == link_id, models.LinkShare.user_id == target.id
        )
    )
    existing = result2.scalar_one_or_none()
    if existing:
        existing.expires_at = expires_at
        existing.shared_by = current_user["user_id"]
    else:
        db.add(models.LinkShare(
            link_id=link_id, user_id=target.id, shared_by=current_user["user_id"], expires_at=expires_at,
        ))
    await db.commit()

    await publish(
        "snip.events",
        "link.shared",
        {
            "link_id": link_id,
            "link_code": link.code,
            "target_user_id": target.id,
            "actor_email": current_user.get("email", ""),
            "workspace_id": link.workspace_id,
        },
    )
    return {"message": f"Shared with {target.email}", "expires_at": expires_at}
