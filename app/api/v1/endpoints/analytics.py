from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends
from .... import models
from ....database.session import get_db
from ....core.dependencies import get_current_user
from .links import get_link_or_404, require_link_read_access

router = APIRouter()


@router.get("/links/{link_id}/stats")
async def link_stats(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    await require_link_read_access(db, current_user, link)

    result = await db.execute(select(models.Click).filter(models.Click.link_id == link_id))
    clicks = result.scalars().all()
    total_clicks = len(clicks)
    unique_visitors = len({c.ip_hash for c in clicks if c.ip_hash})
    referrers = [c.referrer for c in clicks if c.referrer]
    top_source = max(set(referrers), key=referrers.count) if referrers else None

    return {"total_clicks": total_clicks, "unique_visitors": unique_visitors, "top_source": top_source}
