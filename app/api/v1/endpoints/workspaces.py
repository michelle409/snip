from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....core.permissions import require_workspace_access, get_membership, COMPANY_ADMIN_ROLES
from ....schemas import CreateWorkspaceRequest, AddWorkspaceMemberRequest

router = APIRouter()


@router.post("/workspaces")
async def create_workspace(data: CreateWorkspaceRequest, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] not in COMPANY_ADMIN_ROLES:
        raise HTTPException(status_code=403, detail="Only coordinators or admins can create workspaces")

    workspace = models.Workspace(
        tenant_id=current_user["tenant_id"],
        name=data.name,
        description=data.description,
        created_by=current_user["user_id"],
    )
    db.add(workspace)
    await db.commit()
    await db.refresh(workspace)

    db.add(models.WorkspaceMembership(workspace_id=workspace.id, user_id=current_user["user_id"], workspace_role="member"))
    await db.commit()

    return {"id": workspace.id, "name": workspace.name, "description": workspace.description}


@router.get("/workspaces")
async def list_workspaces(current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] in COMPANY_ADMIN_ROLES:
        result = await db.execute(select(models.Workspace).filter(models.Workspace.tenant_id == current_user["tenant_id"]))
        workspaces = result.scalars().all()
        return [{"id": w.id, "name": w.name, "description": w.description, "your_role": "coordinator"} for w in workspaces]

    result = await db.execute(select(models.WorkspaceMembership).filter(models.WorkspaceMembership.user_id == current_user["user_id"]))
    memberships = result.scalars().all()
    out = []
    for m in memberships:
        w_result = await db.execute(select(models.Workspace).filter(models.Workspace.id == m.workspace_id))
        w = w_result.scalar_one_or_none()
        if w:
            out.append({"id": w.id, "name": w.name, "description": w.description, "your_role": m.workspace_role})
    return out


@router.get("/workspaces/{workspace_id}/people")
async def list_people(workspace_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    workspace, role = await require_workspace_access(db, current_user, workspace_id)
    result = await db.execute(select(models.WorkspaceMembership).filter(models.WorkspaceMembership.workspace_id == workspace_id))
    memberships = result.scalars().all()
    out = []
    for m in memberships:
        u_result = await db.execute(select(models.User).filter(models.User.id == m.user_id))
        user = u_result.scalar_one_or_none()
        if user:
            out.append({"user_id": user.id, "full_name": user.full_name, "email": user.email,
                        "company_role": user.role, "workspace_role": m.workspace_role})
    return out


@router.post("/workspaces/{workspace_id}/people")
async def add_person(workspace_id: int, data: AddWorkspaceMemberRequest, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    workspace, role = await require_workspace_access(db, current_user, workspace_id)
    if role != "coordinator":
        raise HTTPException(status_code=403, detail="Only coordinators or admins can add people to a workspace")

    result = await db.execute(
        select(models.User).filter(models.User.email == data.email, models.User.tenant_id == current_user["tenant_id"])
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="No user with that email in your company")

    existing = await get_membership(db, workspace_id, user.id)
    if existing:
        raise HTTPException(status_code=409, detail="That person is already in this workspace")

    membership = models.WorkspaceMembership(workspace_id=workspace_id, user_id=user.id, workspace_role=data.workspace_role)
    db.add(membership)
    await db.commit()
    return {"message": f"{user.full_name} added as {data.workspace_role}"}


@router.delete("/workspaces/{workspace_id}/people/{user_id}")
async def remove_person(workspace_id: int, user_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    workspace, role = await require_workspace_access(db, current_user, workspace_id)
    if role != "coordinator":
        raise HTTPException(status_code=403, detail="Only coordinators or admins can remove people from a workspace")

    membership = await get_membership(db, workspace_id, user_id)
    if not membership:
        raise HTTPException(status_code=404, detail="That person isn't in this workspace")

    await db.delete(membership)
    await db.commit()
    return {"message": "Removed"}
