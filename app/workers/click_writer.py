"""
Click writer worker — consumes messages from clicks.write queue
and writes them to Postgres.

Run with: python -m app.workers.click_writer

This is a SEPARATE process from the FastAPI server.
"""
import json
import asyncio
import aio_pika
from sqlalchemy import text
from ..database.session import AsyncSessionLocal
from .. import models

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
QUEUE_NAME = "clicks.write"
CONSUMER_NAME = "click_writer"
BATCH_SIZE = 200  # process up to 200 messages at once (FR-MQ5)


async def process_message(message: aio_pika.IncomingMessage):
    """Process one click message.

    The idempotency pattern (FR-ID1):
    1. BEGIN transaction
    2. INSERT INTO processed_events(consumer, event_id) ON CONFLICT DO NOTHING
    3. If 0 rows inserted → this is a duplicate → ROLLBACK, ack
    4. If 1 row inserted → first time → do the work → COMMIT, ack
    """
    async with message.process(requeue=True):
        # requeue=True means: if we crash before ack, message goes back to the queue

        body = json.loads(message.body)
        event_id = body["event_id"]
        payload = body["payload"]

        async with AsyncSessionLocal() as db:
            # Step 1: try to claim this event
            result = await db.execute(
                text("""
                    INSERT INTO processed_events (consumer, event_id)
                    VALUES (:consumer, :event_id)
                    ON CONFLICT DO NOTHING
                """),
                {"consumer": CONSUMER_NAME, "event_id": event_id},
            )

            if result.rowcount == 0:
                # Already processed — skip
                print(f"[click_writer] SKIP duplicate event_id={event_id}")
                await db.rollback()
                return

            # Step 2: do the actual work — insert the click
            click = models.Click(
                link_id=payload["link_id"],
                referrer=payload.get("referrer"),
                device=payload.get("device"),
                ip_hash=payload.get("ip_hash"),
            )
            db.add(click)

            # Step 3: commit both the processed_events claim AND the click
            await db.commit()
            print(f"[click_writer] WROTE click for link_id={payload['link_id']} event_id={event_id}")


async def main():
    """Connect to RabbitMQ, consume from clicks.write forever."""
    print(f"[click_writer] Starting — listening on {QUEUE_NAME}")

    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()

    # Only take BATCH_SIZE unacked messages at a time
    await channel.set_qos(prefetch_count=BATCH_SIZE)

    queue = await channel.declare_queue(QUEUE_NAME, durable=True)
    await queue.consume(process_message)

    print(f"[click_writer] Ready — waiting for messages...")

    # Keep running forever
    try:
        await asyncio.Future()  # block forever
    except KeyboardInterrupt:
        print("[click_writer] Shutting down...")
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
