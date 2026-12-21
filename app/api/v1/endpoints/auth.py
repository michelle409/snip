import os
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, HTTPException, Depends
from .... import models
from ....database.session import get_db
from ....schemas import (
    SignupRequest, SignupResponse, VerifyOtpRequest, LoginRequest,
    ResetPasswordRequest, ResetPasswordConfirmRequest, ResetPasswordMagicLinkConfirmRequest,
)
from ....core.security import hash_password, verify_password, create_access_token, generate_magic_link_token
from ....core.config import FRONTEND_BASE_URL
from ....services.email_service import send_email, render_email_html
from ....services.otp_service import generate_and_send_otp, verify_otp
from datetime import datetime, timedelta

router = APIRouter()

PUBLIC_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com",
    "yahoo.com", "yahoo.co.in", "icloud.com", "aol.com", "protonmail.com",
    "rediffmail.com", "zoho.com",
}


@router.post("/signup", response_model=SignupResponse)
async def signup(data: SignupRequest, db: AsyncSession = Depends(get_db)):
    domain = data.company_email_domain.strip().lower()

    if domain in PUBLIC_EMAIL_DOMAINS:
        raise HTTPException(status_code=422, detail="Please sign up with your company email domain, not a personal email provider")

    result = await db.execute(
        select(models.Tenant).filter(models.Tenant.email_domain == domain)
    )
    existing = result.scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="A workspace with this email domain already exists")

    new_tenant = models.Tenant(
        name=data.workspace_name,
        email_domain=domain,
    )
    db.add(new_tenant)
    await db.flush()

    new_user = models.User(
        tenant_id=new_tenant.id,
        full_name=data.full_name,
        email=data.work_email,
        password_hash=hash_password(data.password),
        role="admin",
        status="pending_verification",
        must_set_password=False,
    )
    db.add(new_user)
    await db.flush()
    await db.commit()

    await generate_and_send_otp(
        db, new_user, purpose="signup_verification",
        subject="{code} is your Snip verification code",
        body_prefix="Your verification code is"
    )

    return {"message": "Signup successful, check your email for a verification code", "tenant_id": new_tenant.id}


@router.post("/signup/verify-otp")
async def verify_signup_otp(data: VerifyOtpRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).filter(models.User.email == data.email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid code")

    await verify_otp(db, user, purpose="signup_verification", submitted_code=data.otp_code)

    user.status = "active"
    await db.commit()

    token = create_access_token({"user_id": user.id, "tenant_id": user.tenant_id, "role": user.role})
    return {"token": token, "message": "Account verified"}


@router.post("/login")
async def login(data: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).filter(models.User.email == data.email))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=400, detail="Invalid email or password")

    if user.status != "active":
        raise HTTPException(status_code=403, detail="Account not active")

    await generate_and_send_otp(
        db, user, purpose="login",
        subject="{code} is your Snip login code",
        body_prefix="Your login code is"
    )

    return {"message": "OTP sent, check your email"}


@router.post("/login/verify-otp")
async def verify_login_otp(data: VerifyOtpRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).filter(models.User.email == data.email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid code")

    await verify_otp(db, user, purpose="login", submitted_code=data.otp_code)

    token = create_access_token({"user_id": user.id, "tenant_id": user.tenant_id, "role": user.role})
    return {"token": token, "message": "Login successful"}


@router.post("/password-reset/request")
async def request_password_reset(data: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).filter(models.User.email == data.email))
    user = result.scalar_one_or_none()
    if user:
        await generate_and_send_otp(
            db, user, purpose="password_reset",
            subject="{code} is your Snip password reset code",
            body_prefix="Your password reset code is"
        )
    return {"message": "If that email exists, a reset code has been sent"}


@router.post("/password-reset/confirm")
async def confirm_password_reset(data: ResetPasswordConfirmRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).filter(models.User.email == data.email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid code")

    await verify_otp(db, user, purpose="password_reset", submitted_code=data.otp_code)

    user.password_hash = hash_password(data.new_password)
    await db.commit()

    return {"message": "Password reset successful, you can now sign in"}


@router.post("/password-reset/magic-link/request")
async def request_password_reset_link(data: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).filter(models.User.email == data.email))
    user = result.scalar_one_or_none()
    if user:
        plain_token = generate_magic_link_token()
        token_hash = hash_password(plain_token)

        reset_link = models.MagicLinkToken(
            user_id=user.id,
            purpose="password_reset",
            token_hash=token_hash,
            expires_at=datetime.utcnow() + timedelta(minutes=30),
        )
        db.add(reset_link)
        await db.commit()

        reset_url = f"{FRONTEND_BASE_URL}/password-reset/magic-link?token={plain_token}"
        send_email(
            to_email=user.email,
            subject="Reset your Snip password",
            body=f"Click this link to reset your password: {reset_url}",
            html=render_email_html(
                heading="Reset your password",
                message="We received a request to reset your Snip password. Click below to choose a new one. This link expires in 30 minutes.",
                button_text="Reset password",
                button_url=reset_url,
            ),
        )

    return {"message": "If that email exists, a reset link has been sent"}


@router.post("/password-reset/magic-link/confirm")
async def confirm_password_reset_link(data: ResetPasswordMagicLinkConfirmRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(models.MagicLinkToken).filter(
            models.MagicLinkToken.purpose == "password_reset",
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
        raise HTTPException(status_code=400, detail="This reset link is invalid or already used")

    if matching.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="This reset link has expired")

    user_result = await db.execute(select(models.User).filter(models.User.id == matching.user_id))
    user = user_result.scalar_one_or_none()
    user.password_hash = hash_password(data.new_password)
    matching.used = True
    await db.commit()

    return {"message": "Password reset successful, you can now sign in"}
