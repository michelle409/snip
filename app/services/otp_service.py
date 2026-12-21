import secrets
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException
from .. import models
from ..core.security import hash_password, verify_password
from .email_service import render_email_html
from .rabbitmq import publish


async def generate_and_send_otp(
    db: AsyncSession,
    user,
    purpose: str,
    subject: str,
    body_prefix: str,
) -> None:
    otp_code = str(secrets.randbelow(900000) + 100000)
    otp_hash = hash_password(otp_code)

    otp_row = models.Otp(
        user_id=user.id,
        purpose=purpose,
        code_hash=otp_hash,
        expires_at=datetime.utcnow() + timedelta(minutes=10),
    )
    db.add(otp_row)
    await db.commit()

    plain_subject = subject.format(code=otp_code)
    plain_body = f"{body_prefix} {otp_code}. It expires in 10 minutes."
    html_body = render_email_html(
        heading="Your verification code",
        message=(
            f"{body_prefix} "
            f"<strong style='color:#ffffff; font-size:22px; letter-spacing:4px;'>{otp_code}</strong>"
            "<br>It expires in 10 minutes."
        ),
    )

    # Publish via queue with priority=9 so OTP emails jump the queue (AC21)
    await publish(
        "",
        "email.send",
        {
            "to_email": user.email,
            "subject": plain_subject,
            "body": plain_body,
            "html": html_body,
        },
        priority=9,
    )


async def verify_otp(
    db: AsyncSession,
    user,
    purpose: str,
    submitted_code: str,
) -> None:
    result = await db.execute(
        select(models.Otp)
        .filter(models.Otp.user_id == user.id, models.Otp.purpose == purpose)
        .order_by(models.Otp.created_at.desc())
    )
    otp_row = result.scalars().first()
    if not otp_row:
        raise HTTPException(status_code=400, detail="Invalid code")

    if otp_row.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Code expired")

    if otp_row.attempts >= 5:
        raise HTTPException(status_code=429, detail="Too many attempts, request a new code")

    if not verify_password(submitted_code, otp_row.code_hash):
        otp_row.attempts += 1
        await db.commit()
        raise HTTPException(status_code=400, detail="Invalid code")

    await db.delete(otp_row)
    await db.commit()
