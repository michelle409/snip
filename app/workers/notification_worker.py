"""
Notification worker — consumes notify.inapp, inserts Notification rows.

AC19: publish link.shared / report.ready → in-app notifications
Run with: python -m app.workers.notification_worker
"""
import json
import asyncio
from typing import List, Tuple, Optional

import aio_pika
from sqlalchemy import text

from ..database.session import AsyncSessionLocal
from .. import models

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
QUEUE_NAME = "notify.inapp"
CONSUMER_NAME = "notification_worker"


def _resolve_notifications(
    event_type: str, payload: dict
) -> List[Tuple[int, str, Optional[str], Optional[str]]]:
    """Return list of (user_id, title, body, link) tuples to create."""
    if event_type == "link.shared":
        uid = payload.get("target_user_id")
        if not uid:
            return []
        code = payload.get("link_code", "")
        actor = payload.get("actor_email", "Someone")
        workspace_id = payload.get("workspace_id")
        link = f"/dashboard/w/{workspace_id}/links" if workspace_id else None
        return [(uid, "Link shared with you", f"{actor} shared link /{code} with you.", link)]

    if event_type == "report.ready":
        uid = payload.get("requested_by")
        if not uid:
            return []
        rid = payload.get("report_id", "")
        workspace_id = payload.get("workspace_id")
        link = f"/dashboard/w/{workspace_id}/reports" if workspace_id else None
        return [(uid, "Report ready", f"Report #{rid} is ready to download.", link)]

    if event_type == "link.spike":
        uid = payload.get("user_id")
        if not uid:
            return []
        code = payload.get("link_code", "")
        count = payload.get("count", "")
        workspace_id = payload.get("workspace_id")
        link = f"/dashboard/w/{workspace_id}/links" if workspace_id else None
        return [(uid, "Link spike detected", f"Link /{code} received {count} clicks in the last hour.", link)]

    if event_type == "share.expiring":
        uid = payload.get("user_id")
        if not uid:
            return []
        code = payload.get("link_code", "")
        return [(uid, "Share expiring soon", f"A share for link /{code} is expiring soon.", None)]

    if event_type == "link.updated":
        uid = payload.get("user_id")
        if not uid:
            return []
        code = payload.get("link_code", "")
        return [(uid, "Link updated", f"Link /{code} was updated.", None)]

    if event_type == "link.deleted":
        uid = payload.get("user_id")
        if not uid:
            return []
        code = payload.get("link_code", "")
        return [(uid, "Link deleted", f"Link /{code} was deleted.", None)]

    return []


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
                print(f"[notification_worker] SKIP duplicate event_id={event_id}")
                return

            notifications = _resolve_notifications(event_type, payload)
            for uid, title, notif_body, link in notifications:
                notif = models.Notification(
                    user_id=uid,
                    type=event_type,
                    title=title,
                    body=notif_body,
                    link=link,
                )
                db.add(notif)

            await db.commit()
            print(
                f"[notification_worker] DONE event_id={event_id} "
                f"type={event_type} count={len(notifications)}"
            )


async def main() -> None:
    print(f"[notification_worker] Starting — listening on {QUEUE_NAME}")

    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue(QUEUE_NAME, durable=True)
    await queue.consume(process_message)

    print("[notification_worker] Ready — waiting for messages…")
    try:
        await asyncio.Future()
    except KeyboardInterrupt:
        print("[notification_worker] Shutting down…")
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
