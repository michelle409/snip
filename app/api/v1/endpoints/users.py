from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user

router = APIRouter()


@router.get("/users")
async def list_users(current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only admins can list users")

    result = await db.execute(select(models.User).filter(models.User.tenant_id == current_user["tenant_id"]))
    users = result.scalars().all()
    return [
        {
            "id": u.id,
            "full_name": u.full_name,
            "email": u.email,
            "role": u.role,
            "status": u.status,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        }
        for u in users
    ]


@router.patch("/users/{user_id}/status")
async def set_user_status(user_id: int, data: dict, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only admins can change user status")

    new_status = data.get("status")
    if new_status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="status must be 'active' or 'disabled'")

    result = await db.execute(
        select(models.User).filter(
            models.User.id == user_id, models.User.tenant_id == current_user["tenant_id"]
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.status = new_status
    await db.commit()
    return {"message": f"User {new_status}"}
