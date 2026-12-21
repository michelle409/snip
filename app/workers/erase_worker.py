"""
Erase worker — consumes trash.erase, permanently deletes soft-deleted links.

AC22: message dead-letters from trash.delay after TRASH_TTL_MS ms.
      If link was restored (deleted_at IS NULL), skip — no-op.
      Otherwise: delete clicks, link_shares, then link row.

Run with: python -m app.workers.erase_worker
"""
import json
import asyncio
from datetime import datetime

import aio_pika
from sqlalchemy import select, delete, text

from ..database.session import AsyncSessionLocal
from .. import models

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
QUEUE_NAME = "trash.erase"
CONSUMER_NAME = "erase_worker"


async def process_message(message: aio_pika.IncomingMessage) -> None:
    async with message.process(requeue=False):
        body = json.loads(message.body)
        event_id = body["event_id"]
        payload = body.get("payload", {})
        link_id = payload.get("link_id")
        link_code = payload.get("link_code", "")

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    "INSERT INTO processed_events (consumer, event_id) "
                    "VALUES (:consumer, :event_id) ON CONFLICT DO NOTHING"
                ),
                {"consumer": CONSUMER_NAME, "event_id": event_id},
            )
            if result.rowcount == 0:
                print(f"[erase_worker] SKIP duplicate event_id={event_id}")
                return

            link_q = await db.execute(
                select(models.Link).filter(models.Link.id == link_id)
            )
            link = link_q.scalars().first()

            if not link:
                print(f"[erase_worker] SKIP link_id={link_id} not found")
                return

            if link.deleted_at is None:
                # Link was restored — do not erase
                print(
                    f"[erase_worker] SKIP link_id={link_id} code={link_code} "
                    f"restored (deleted_at is NULL)"
                )
                return

            await db.execute(
                delete(models.Click).filter(models.Click.link_id == link_id)
            )
            await db.execute(
                delete(models.LinkShare).filter(models.LinkShare.link_id == link_id)
            )
            await db.delete(link)
            await db.commit()

            print(
                f"[erase_worker] ERASED link_id={link_id} code={link_code}"
            )


async def main() -> None:
    print(f"[erase_worker] Starting — listening on {QUEUE_NAME}")

    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue(QUEUE_NAME, durable=True)
    await queue.consume(process_message)

    print("[erase_worker] Ready — waiting for messages…")
    try:
        await asyncio.Future()
    except KeyboardInterrupt:
        print("[erase_worker] Shutting down…")
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
