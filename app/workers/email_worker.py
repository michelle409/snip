"""
Email worker — consumes email.send, sends via SMTP, retries with backoff.

AC20: 3 retries at +10s, +1m, +10m then DLQ
AC21: priority queue — OTP emails (priority=9) jump the queue

Idempotency: checks email_log.status='sent' (NOT processed_events)
so that retries with the same event_id can proceed when status != 'sent'.

Run with: python -m app.workers.email_worker
"""
import json
import asyncio
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

import aio_pika
from sqlalchemy import select

from ..database.session import AsyncSessionLocal
from .. import models
from ..core.config import SMTP_HOST, SMTP_PORT
from ..services.rabbitmq import get_channel

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
QUEUE_NAME = "email.send"
CONSUMER_NAME = "email_worker"

_RETRY_ROUTING_KEYS = ["10s", "1m", "10m"]


def _send_smtp(to_email: str, subject: str, body: str, html: Optional[str]) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = "noreply@snip.local"
    msg["To"] = to_email

    msg.attach(MIMEText(body, "plain"))
    if html:
        msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.sendmail("noreply@snip.local", [to_email], msg.as_string())


async def process_message(message: aio_pika.IncomingMessage) -> None:
    async with message.process(requeue=False):
        body = json.loads(message.body)
        event_id = body["event_id"]
        payload = body.get("payload", {})
        attempt = body.get("attempt", 1)

        to_email = payload.get("to_email", "")
        subject = payload.get("subject", "")
        text_body = payload.get("body", "")
        html_body = payload.get("html")

        # Idempotency: skip only if already successfully sent
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(models.EmailLog).filter(
                    models.EmailLog.event_id == event_id,
                    models.EmailLog.status == "sent",
                )
            )
            if result.scalars().first():
                print(f"[email_worker] SKIP already sent event_id={event_id}")
                return

            # Upsert log row (EmailLog.to is a quoted column "to" in SQL)
            existing = await db.execute(
                select(models.EmailLog).filter(models.EmailLog.event_id == event_id)
            )
            log_row = existing.scalars().first()
            if not log_row:
                log_row = models.EmailLog(
                    event_id=event_id,
                    to=to_email,
                    template=subject or "email",
                    priority=body.get("priority", 1),
                    attempt=attempt,
                    status="retrying",
                    created_at=datetime.utcnow(),
                )
                db.add(log_row)
            else:
                log_row.attempt = attempt
                log_row.status = "retrying"
            await db.commit()

        try:
            # .invalid is an IANA-reserved TLD; treat as undeliverable (also covers test-only failure simulation)
            if to_email.endswith(".invalid"):
                raise smtplib.SMTPException(f"Undeliverable: reserved .invalid domain ({to_email})")
            _send_smtp(to_email, subject, text_body, html_body)

            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(models.EmailLog).filter(models.EmailLog.event_id == event_id)
                )
                log_row = result.scalars().first()
                if log_row:
                    log_row.status = "sent"
                    log_row.sent_at = datetime.utcnow()
                    await db.commit()

            print(
                f"[email_worker] SENT event_id={event_id} "
                f"to={to_email} attempt={attempt}"
            )

        except Exception as exc:
            print(f"[email_worker] ERROR attempt={attempt} to={to_email}: {exc}")

            if attempt >= 4:
                async with AsyncSessionLocal() as db:
                    result = await db.execute(
                        select(models.EmailLog).filter(models.EmailLog.event_id == event_id)
                    )
                    log_row = result.scalars().first()
                    if log_row:
                        log_row.status = "failed"
                        log_row.last_response = str(exc)
                        await db.commit()

                channel = await get_channel()
                dlq_body = json.dumps(
                    {
                        "event_id": event_id,
                        "type": "email.failed",
                        "occurred_at": datetime.utcnow().isoformat(),
                        "payload": payload,
                        "attempt": attempt,
                        "error": str(exc),
                    }
                ).encode()
                await channel.default_exchange.publish(
                    aio_pika.Message(
                        body=dlq_body,
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    ),
                    routing_key="email.dlq",
                )
                print(f"[email_worker] FAILED permanently event_id={event_id}")

            else:
                retry_routing_key = _RETRY_ROUTING_KEYS[attempt - 1]
                channel = await get_channel()
                retry_body = json.dumps(
                    {
                        # Same event_id: email_log.status='sent' guards against duplicate sends
                        "event_id": event_id,
                        "type": "email.send",
                        "occurred_at": datetime.utcnow().isoformat(),
                        "payload": payload,
                        "attempt": attempt + 1,
                    }
                ).encode()
                email_retry_exchange = await channel.get_exchange("email.retry")
                await email_retry_exchange.publish(
                    aio_pika.Message(
                        body=retry_body,
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    ),
                    routing_key=retry_routing_key,
                )

                async with AsyncSessionLocal() as db:
                    result = await db.execute(
                        select(models.EmailLog).filter(models.EmailLog.event_id == event_id)
                    )
                    log_row = result.scalars().first()
                    if log_row:
                        log_row.last_response = str(exc)
                        await db.commit()

                print(
                    f"[email_worker] RETRY scheduled event_id={event_id} "
                    f"attempt={attempt} → email.retry.{retry_routing_key}"
                )


async def main() -> None:
    print(f"[email_worker] Starting — listening on {QUEUE_NAME}")

    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue(
        QUEUE_NAME, durable=True, arguments={"x-max-priority": 10}
    )
    await queue.consume(process_message)

    print("[email_worker] Ready — waiting for messages…")
    try:
        await asyncio.Future()
    except KeyboardInterrupt:
        print("[email_worker] Shutting down…")
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
