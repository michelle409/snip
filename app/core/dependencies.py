from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from .security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")


async def get_current_user(token: str = Depends(oauth2_scheme)) -> dict:
    from ..database.session import AsyncSessionLocal
    from .. import models

    try:
        payload = decode_access_token(token)
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(models.User).filter(models.User.id == payload.get("user_id")))
        user = result.scalar_one_or_none()
        if not user or user.status == "disabled":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account disabled or not found")

    return payload
