from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException
from datetime import datetime, timedelta
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....core.security import hash_password, verify_password, generate_magic_link_token
from ....core.config import FRONTEND_BASE_URL
from ....schemas import AddUserRequest, AcceptInviteRequest
from ....services.email_service import render_email_html
from ....services.rabbitmq import publish

router = APIRouter()


@router.post("/users")
async def invite_user(data: AddUserRequest, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only admins can invite users")

    new_user = models.User(
        tenant_id=current_user["tenant_id"],
        full_name=data.full_name,
        email=data.work_email,
        password_hash="",
        role=data.role,
        status="pending",
        must_set_password=True,
    )
    db.add(new_user)
    await db.flush()

    plain_token = generate_magic_link_token()
    token_hash = hash_password(plain_token)

    magic_link = models.MagicLinkToken(
        user_id=new_user.id,
        purpose="invite",
        token_hash=token_hash,
        expires_at=datetime.utcnow() + timedelta(hours=48),
    )
    db.add(magic_link)
    await db.commit()

    invite_url = f"{FRONTEND_BASE_URL}/invite/accept?token={plain_token}"
    await publish(
        "",
        "email.send",
        {
            "to_email": new_user.email,
            "subject": "You're invited to join Snip",
            "body": f"Click this link to set your password: {invite_url}",
            "html": render_email_html(
                heading="You're invited to join Snip",
                message="You've been invited to join a workspace on Snip. Click below to set your password and activate your account.",
                button_text="Set your password",
                button_url=invite_url,
            ),
        },
    )
    await publish(
        "snip.events",
        "user.invited",
        {"user_id": new_user.id, "email": new_user.email, "tenant_id": current_user["tenant_id"]},
    )
    return {"message": f"Invite sent to {new_user.email}"}


@router.get("/invite/accept")
async def check_invite_token(token: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(models.MagicLinkToken).filter(
            models.MagicLinkToken.purpose == "invite",
            models.MagicLinkToken.used == False,
        )
    )
    all_pending = result.scalars().all()

    matching = None
    for link in all_pending:
        if verify_password(token, link.token_hash):
            matching = link
            break

    if not matching:
        raise HTTPException(status_code=400, detail="This invite link is invalid or already used")

    if matching.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="This invite has expired")

    user_result = await db.execute(select(models.User).filter(models.User.id == matching.user_id))
    user = user_result.scalar_one_or_none()
    return {
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
    }


@router.post("/invite/accept")
async def accept_invite(data: AcceptInviteRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(models.MagicLinkToken).filter(
            models.MagicLinkToken.purpose == "invite",
            models.MagicLinkToken.used == False,
        )
    )
    all_pending = result.scalars().all()

    matching = None
    for link in all_pending:
        if verify_password(data.token, link.token_hash):
            matching = link
            break

    if not matching:
        raise HTTPException(status_code=400, detail="This invite link is invalid or already used")

    if matching.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="This invite has expired")

    user_result = await db.execute(select(models.User).filter(models.User.id == matching.user_id))
    user = user_result.scalar_one_or_none()
    user.password_hash = hash_password(data.password)
    user.status = "active"
    user.must_set_password = False
    matching.used = True
    await db.commit()

    return {"message": "Password set, you can now sign in"}


@router.post("/users/{user_id}/resend")
async def resend_invite(user_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only admins can resend invites")

    result = await db.execute(
        select(models.User).filter(
            models.User.id == user_id, models.User.tenant_id == current_user["tenant_id"]
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.status not in ("pending", "invite_revoked"):
        raise HTTPException(status_code=400, detail="This user has already accepted an invite")

    old_result = await db.execute(
        select(models.MagicLinkToken).filter(
            models.MagicLinkToken.user_id == user.id,
            models.MagicLinkToken.purpose == "invite",
            models.MagicLinkToken.used == False,
        )
    )
    old_tokens = old_result.scalars().all()
    for t in old_tokens:
        t.used = True

    plain_token = generate_magic_link_token()
    token_hash = hash_password(plain_token)
    new_token = models.MagicLinkToken(
        user_id=user.id, purpose="invite", token_hash=token_hash,
        expires_at=datetime.utcnow() + timedelta(hours=48),
    )
    db.add(new_token)
    user.status = "pending"
    await db.commit()

    invite_url = f"{FRONTEND_BASE_URL}/invite/accept?token={plain_token}"
    await publish(
        "",
        "email.send",
        {
            "to_email": user.email,
            "subject": "You're invited to join Snip (new link)",
            "body": f"Click this link to set your password: {invite_url}",
            "html": render_email_html(
                heading="You're invited to join Snip",
                message="Here is a fresh invite link. Your previous invite link no longer works.",
                button_text="Set your password",
                button_url=invite_url,
            ),
        },
    )
    return {"message": f"New invite sent to {user.email}"}


@router.post("/users/{user_id}/revoke")
async def revoke_invite(user_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only admins can revoke invites")

    result = await db.execute(
        select(models.User).filter(
            models.User.id == user_id, models.User.tenant_id == current_user["tenant_id"]
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    token_result = await db.execute(
        select(models.MagicLinkToken).filter(
            models.MagicLinkToken.user_id == user.id,
            models.MagicLinkToken.purpose == "invite",
            models.MagicLinkToken.used == False,
        )
    )
    tokens = token_result.scalars().all()
    for t in tokens:
        t.used = True
    user.status = "invite_revoked"
    await db.commit()
    return {"message": "Invite revoked"}
