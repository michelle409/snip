"""
Idempotency helper for POST endpoints.

Usage:
    cached = await check_idempotency(db, idem_key, user_id, endpoint)
    if cached is not None:
        return cached
    # ... do work ...
    response = {...}
    await save_idempotency(db, idem_key, user_id, endpoint, response)
    return response
"""
import json
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from .. import models


async def check_idempotency(
    db: AsyncSession,
    key: Optional[str],
    user_id: int,
    endpoint: str,
) -> Optional[Dict[str, Any]]:
    """Return cached response if key was seen within 24h, else None."""
    if not key:
        return None
    result = await db.execute(
        select(models.IdempotencyKey).filter(
            models.IdempotencyKey.key == key,
            models.IdempotencyKey.user_id == user_id,
            models.IdempotencyKey.endpoint == endpoint,
            models.IdempotencyKey.created_at >= datetime.utcnow() - timedelta(hours=24),
        )
    )
    row = result.scalars().first()
    if row is not None and row.response_body is not None:
        return row.response_body
    return None


async def save_idempotency(
    db: AsyncSession,
    key: Optional[str],
    user_id: int,
    endpoint: str,
    response: Dict[str, Any],
) -> None:
    """Store the response for this idempotency key (24h TTL enforced at read time)."""
    if not key:
        return
    await db.execute(
        text("""
            INSERT INTO idempotency_keys (key, user_id, endpoint, response_body, created_at)
            VALUES (:key, :user_id, :endpoint, CAST(:response_body AS jsonb), NOW())
            ON CONFLICT (key, user_id, endpoint) DO NOTHING
        """),
        {
            "key": key,
            "user_id": user_id,
            "endpoint": endpoint,
            "response_body": json.dumps(response),
        },
    )
    await db.commit()
