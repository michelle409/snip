import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends, Header
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....core.permissions import require_workspace_access
from ....core.config import BASE_URL
from ....core.idempotency import check_idempotency, save_idempotency
from ....schemas import CreateLinkRequest, UpdateLinkRequest
from ....services.qr_service import generate_and_store_qr
from ....services.cache import cache_link, delete_cached_link, restore_cached_link
from ....services.rabbitmq import publish_to_trash_delay

router = APIRouter()
CODE_ALPHABET = string.ascii_lowercase + string.digits


def generate_code(length=6):
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


async def click_count_for(db: AsyncSession, link_id: int) -> int:
    result = await db.execute(select(func.count()).select_from(models.Click).filter(models.Click.link_id == link_id))
    return result.scalar_one()


async def get_link_or_404(db: AsyncSession, link_id: int) -> models.Link:
    result = await db.execute(select(models.Link).filter(models.Link.id == link_id))
    link = result.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=404, detail="Link not found")
    return link


def can_edit(role: str, link: models.Link, current_user: dict) -> bool:
    if role == "coordinator":
        return True
    if role == "member" and link.owner_id == current_user["user_id"]:
        return True
    return False


async def active_share_for(db: AsyncSession, link_id: int, user_id: int):
    result = await db.execute(
        select(models.LinkShare).filter(
            models.LinkShare.link_id == link_id, models.LinkShare.user_id == user_id
        )
    )
    share = result.scalar_one_or_none()
    if not share:
        return None
    if share.expires_at is not None and share.expires_at < datetime.now(timezone.utc):
        return None
    return share


async def require_link_read_access(db: AsyncSession, current_user: dict, link: models.Link):
    try:
        return await require_workspace_access(db, current_user, link.workspace_id)
    except HTTPException:
        pass

    share = await active_share_for(db, link.id, current_user["user_id"])
    if share:
        return None, "shared_viewer"

    raise HTTPException(status_code=404, detail="Link not found")


@router.post("/workspaces/{workspace_id}/links")
async def create_link(
    workspace_id: int,
    data: CreateLinkRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    cached = await check_idempotency(db, idempotency_key, current_user["user_id"], "POST /links")
    if cached is not None:
        return cached

    workspace, role = await require_workspace_access(db, current_user, workspace_id)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot create links")

    code = data.code or generate_code()
    result = await db.execute(select(models.Link).filter(models.Link.code == code))
    existing = result.scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="That short code is already taken")

    link = models.Link(
        workspace_id=workspace_id,
        code=code,
        destination_url=data.destination_url,
        title=data.title,
        owner_id=current_user["user_id"],
    )
    db.add(link)
    await db.commit()
    await db.refresh(link)
    await cache_link(link)

    generate_and_store_qr(link.code)

    response = {
        "id": link.id, "code": link.code, "short_url": f"{BASE_URL}/{link.code}",
        "destination_url": link.destination_url, "title": link.title, "clicks": 0,
    }
    await save_idempotency(db, idempotency_key, current_user["user_id"], "POST /links", response)
    return response


@router.get("/workspaces/{workspace_id}/links")
async def list_links(workspace_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    workspace, role = await require_workspace_access(db, current_user, workspace_id)

    result = await db.execute(
        select(models.Link)
        .filter(models.Link.workspace_id == workspace_id, models.Link.deleted_at.is_(None))
        .order_by(models.Link.created_at.desc())
    )
    links = result.scalars().all()
    items = []
    for l in links:
        clicks = await click_count_for(db, l.id)
        items.append({
            "id": l.id, "code": l.code, "short_url": f"{BASE_URL}/{l.code}",
            "destination_url": l.destination_url, "title": l.title,
            "owner_id": l.owner_id, "clicks": clicks,
            "you_can_edit": can_edit(role, l, current_user),
        })
    return items


@router.get("/workspaces/{workspace_id}/links/trash")
async def list_trashed_links(workspace_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    workspace, role = await require_workspace_access(db, current_user, workspace_id)

    query = select(models.Link).filter(models.Link.workspace_id == workspace_id, models.Link.deleted_at.isnot(None))
    if role != "coordinator":
        query = query.filter(models.Link.owner_id == current_user["user_id"])

    result = await db.execute(query.order_by(models.Link.deleted_at.desc()))
    links = result.scalars().all()
    return [{"id": l.id, "code": l.code, "title": l.title, "deleted_at": l.deleted_at, "owner_id": l.owner_id} for l in links]


@router.get("/shared-with-me")
async def shared_with_me(current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.LinkShare).filter(models.LinkShare.user_id == current_user["user_id"]))
    shares = result.scalars().all()
    now = datetime.now(timezone.utc)
    out = []
    for s in shares:
        if s.expires_at is not None and s.expires_at < now:
            continue
        link_result = await db.execute(select(models.Link).filter(models.Link.id == s.link_id))
        link = link_result.scalar_one_or_none()
        if not link or link.deleted_at is not None:
            continue
        sharer_result = await db.execute(select(models.User).filter(models.User.id == s.shared_by))
        sharer = sharer_result.scalar_one_or_none()
        out.append({
            "id": link.id, "code": link.code, "short_url": f"{BASE_URL}/{link.code}",
            "title": link.title, "shared_by": sharer.full_name if sharer else None,
            "expires_at": s.expires_at,
        })
    return out


@router.get("/links/{link_id}")
async def get_link(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    _, role = await require_link_read_access(db, current_user, link)
    clicks = await click_count_for(db, link.id)
    return {
        "id": link.id, "code": link.code, "short_url": f"{BASE_URL}/{link.code}",
        "destination_url": link.destination_url, "title": link.title,
        "owner_id": link.owner_id, "deleted": link.deleted_at is not None,
        "clicks": clicks,
        "you_can_edit": can_edit(role, link, current_user) if role != "shared_viewer" else False,
    }


@router.patch("/links/{link_id}")
async def update_link(link_id: int, data: UpdateLinkRequest, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    workspace, role = await require_workspace_access(db, current_user, link.workspace_id)
    if not can_edit(role, link, current_user):
        raise HTTPException(status_code=403, detail="You can only edit links you own")

    if data.destination_url is not None:
        link.destination_url = data.destination_url
    if data.title is not None:
        link.title = data.title
    await db.commit()
    await db.refresh(link)
    await cache_link(link)
    return {"message": "Link updated"}


@router.delete("/links/{link_id}")
async def delete_link(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    workspace, role = await require_workspace_access(db, current_user, link.workspace_id)
    if not can_edit(role, link, current_user):
        raise HTTPException(status_code=403, detail="You can only delete links you own")

    link_code = link.code
    link.deleted_at = func.now()
    await db.commit()
    await delete_cached_link(link_code)
    await publish_to_trash_delay(link_id, link_code)
    return {"message": "Link moved to trash"}


@router.post("/links/{link_id}/restore")
async def restore_link(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    workspace, role = await require_workspace_access(db, current_user, link.workspace_id)
    if not can_edit(role, link, current_user):
        raise HTTPException(status_code=403, detail="You can only restore links you own")

    link.deleted_at = None
    await db.commit()
    await db.refresh(link)
    await restore_cached_link(link)
    return {"message": "Link restored"}


@router.get("/links/{link_id}/test-redirect")
async def test_redirect(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    await require_workspace_access(db, current_user, link.workspace_id)

    steps = [
        {"t": "0 ms", "label": f"GET {BASE_URL}/{link.code}"},
        {"t": "skipped", "label": "Rate limit: skipped (not implemented yet)"},
    ]
    if link.deleted_at is not None:
        steps.append({"t": "3 ms", "label": "Link found but in Trash - would respond 410 Gone"})
        return {"steps": steps, "final": "410 Gone"}

    steps.append({"t": "3 ms", "label": "Link found in Postgres (unique index on code)"})
    steps.append({"t": "5 ms", "label": f"302 -> {link.destination_url}"})
    steps.append({"t": "note", "label": "Click row not written - test redirects are not counted"})
    return {"steps": steps, "final": f"302 Found -> {link.destination_url}"}
