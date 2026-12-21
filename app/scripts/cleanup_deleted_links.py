"""
30-day cleanup job: permanently deletes links that have been in trash
for more than 30 days, and removes their Redis cache entries.

Run manually:   python -m app.scripts.cleanup_deleted_links
Schedule via:    cron, systemd timer, or any task scheduler
"""
import asyncio
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, delete
from app.database.session import AsyncSessionLocal
from app import models
import redis.asyncio as aioredis


async def cleanup():
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    print(f"[CLEANUP] Purging links deleted before {cutoff.isoformat()}")

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(models.Link).filter(
                models.Link.deleted_at.isnot(None),
                models.Link.deleted_at < cutoff,
            )
        )
        expired_links = result.scalars().all()

        if not expired_links:
            print("[CLEANUP] No expired links found. Done.")
            return

        print(f"[CLEANUP] Found {len(expired_links)} link(s) to permanently delete.")

        r = aioredis.Redis(host="localhost", port=6379, decode_responses=True)

        for link in expired_links:
            await r.delete(f"link:{link.code}")

            await db.execute(
                delete(models.Click).where(models.Click.link_id == link.id)
            )
            await db.execute(
                delete(models.LinkShare).where(models.LinkShare.link_id == link.id)
            )
            await db.delete(link)

            print(f"[CLEANUP] Purged link id={link.id} code={link.code} (deleted_at={link.deleted_at})")

        await r.close()
        await db.commit()
        print(f"[CLEANUP] Done. {len(expired_links)} link(s) permanently removed.")


if __name__ == "__main__":
    asyncio.run(cleanup())
