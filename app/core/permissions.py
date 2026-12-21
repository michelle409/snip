from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException
from .. import models

COMPANY_ADMIN_ROLES = ("admin", "coordinator")


async def get_membership(db: AsyncSession, workspace_id: int, user_id: int):
    result = await db.execute(
        select(models.WorkspaceMembership).filter(
            models.WorkspaceMembership.workspace_id == workspace_id,
            models.WorkspaceMembership.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def require_workspace_access(db: AsyncSession, current_user: dict, workspace_id: int):
    result = await db.execute(select(models.Workspace).filter(models.Workspace.id == workspace_id))
    workspace = result.scalar_one_or_none()
    if not workspace or workspace.tenant_id != current_user["tenant_id"]:
        raise HTTPException(status_code=404, detail="Workspace not found")

    if current_user["role"] in COMPANY_ADMIN_ROLES:
        return workspace, "coordinator"

    membership = await get_membership(db, workspace_id, current_user["user_id"])
    if not membership:
        raise HTTPException(status_code=403, detail="You are not a member of this workspace")

    return workspace, membership.workspace_role
