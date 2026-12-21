"""
Audit worker — consumes audit.write (bound with routing key #), writes EventLog rows.

AC19: every event published to snip.events is recorded.
Run with: python -m app.workers.audit_worker
"""
import json
import asyncio
from datetime import datetime

import aio_pika
from sqlalchemy import text

from ..database.session import AsyncSessionLocal
from .. import models

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
QUEUE_NAME = "audit.write"
CONSUMER_NAME = "audit_worker"


async def process_message(message: aio_pika.IncomingMessage) -> None:
    async with message.process(requeue=False):
        body = json.loads(message.body)
        event_id = body["event_id"]
        event_type = body.get("type", "")
        payload = body.get("payload", {})

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    "INSERT INTO processed_events (consumer, event_id) "
                    "VALUES (:consumer, :event_id) ON CONFLICT DO NOTHING"
                ),
                {"consumer": CONSUMER_NAME, "event_id": event_id},
            )
            if result.rowcount == 0:
                print(f"[audit_worker] SKIP duplicate event_id={event_id}")
                return

            actor_id = (
                payload.get("user_id")
                or payload.get("requested_by")
                or payload.get("actor_id")
            )
            workspace_id = payload.get("workspace_id")

            log = models.EventLog(
                event_id=event_id,
                event_type=event_type,
                actor_id=actor_id,
                workspace_id=workspace_id,
                payload=payload,
                created_at=datetime.utcnow(),
            )
            db.add(log)
            await db.commit()
            print(f"[audit_worker] LOGGED event_id={event_id} type={event_type}")


async def main() -> None:
    print(f"[audit_worker] Starting — listening on {QUEUE_NAME}")

    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue(QUEUE_NAME, durable=True)
    await queue.consume(process_message)

    print("[audit_worker] Ready — waiting for messages…")
    try:
        await asyncio.Future()
    except KeyboardInterrupt:
        print("[audit_worker] Shutting down…")
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
