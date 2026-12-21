"""
Report builder worker — consumes from reports.build queue,
queries clicks, builds CSV, marks report as ready.

AC17: status moves queued → running → ready
AC18: 3 retries at +30s, +2m, +10m then status=failed + reports.build.dlq

Run with: python -m app.workers.report_builder
"""
import json
import asyncio
import os
import uuid
from datetime import datetime, timedelta

import aio_pika
from sqlalchemy import select, text

from ..database.session import AsyncSessionLocal
from .. import models
from ..services.rabbitmq import get_channel

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
QUEUE_NAME = "reports.build"
CONSUMER_NAME = "report_builder"
MAX_RETRIES = 3  # 3 retries = 4 total attempts

REPORTS_DIR = "generated_reports"

# Retry routing keys and their order: attempt 1 → 30s, 2 → 2m, 3 → 10m
_RETRY_ROUTING_KEYS = ["30s", "2m", "10m"]


async def build_report(report_id: int, workspace_id: int, date_range: str) -> str:
    """Query clicks and write a CSV.  Returns the absolute file path."""
    os.makedirs(REPORTS_DIR, exist_ok=True)

    start_str, end_str = date_range.split(",")
    start_date = datetime.strptime(start_str.strip(), "%Y-%m-%d")
    end_date = datetime.strptime(end_str.strip(), "%Y-%m-%d") + timedelta(days=1)

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(models.Report).filter(models.Report.id == report_id)
        )
        report = result.scalars().first()
        if not report:
            raise ValueError(f"Report {report_id} not found")

        report.status = "running"
        report.progress = 0.0
        await db.commit()

        link_ids_q = await db.execute(
            select(models.Link.id).filter(models.Link.workspace_id == workspace_id)
        )
        link_ids = [r[0] for r in link_ids_q.fetchall()]

        if link_ids:
            clicks_q = await db.execute(
                select(models.Click)
                .filter(
                    models.Click.link_id.in_(link_ids),
                    models.Click.at >= start_date,
                    models.Click.at <= end_date,
                )
                .order_by(models.Click.at.desc())
            )
            clicks_data = clicks_q.scalars().all()
        else:
            clicks_data = []

        report.progress = 0.5
        await db.commit()

        file_path = os.path.join(REPORTS_DIR, f"report_{report_id}.csv")
        with open(file_path, "w") as f:
            f.write("link_id,clicked_at,referrer,device,ip_hash\n")
            for click in clicks_data:
                at_str = click.at.isoformat() if click.at else ""
                f.write(
                    f"{click.link_id},{at_str},{click.referrer or ''},"
                    f"{click.device or ''},{click.ip_hash or ''}\n"
                )

        report.status = "ready"
        report.progress = 1.0
        report.file_url = os.path.abspath(file_path)
        report.expires_at = datetime.utcnow() + timedelta(days=7)
        await db.commit()

        print(
            f"[report_builder] DONE report_id={report_id} "
            f"clicks={len(clicks_data)} file={file_path}"
        )
        return file_path


async def process_message(message: aio_pika.IncomingMessage) -> None:
    async with message.process(requeue=False):
        body = json.loads(message.body)
        event_id = body["event_id"]
        payload = body["payload"]
        report_id = payload["report_id"]
        attempt = body.get("attempt", 1)

        # Idempotency: each attempt has a unique event_id (retries use new UUIDs)
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    "INSERT INTO processed_events (consumer, event_id) "
                    "VALUES (:consumer, :event_id) ON CONFLICT DO NOTHING"
                ),
                {"consumer": CONSUMER_NAME, "event_id": event_id},
            )
            if result.rowcount == 0:
                print(f"[report_builder] SKIP duplicate event_id={event_id}")
                return
            await db.commit()

        try:
            await build_report(
                report_id=report_id,
                workspace_id=payload["workspace_id"],
                date_range=payload["date_range"],
            )
            # Publish report.ready after success
            from ..services.rabbitmq import publish as _publish
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(models.Report).filter(models.Report.id == report_id)
                )
                report = result.scalars().first()
                if report:
                    await _publish(
                        "snip.events",
                        "report.ready",
                        {
                            "report_id": report_id,
                            "requested_by": report.requested_by,
                            "workspace_id": report.workspace_id,
                        },
                    )

        except Exception as exc:
            print(f"[report_builder] ERROR attempt={attempt} report_id={report_id}: {exc}")

            if attempt >= 4:
                # Permanently failed — mark in DB and send to DLQ
                async with AsyncSessionLocal() as db:
                    result = await db.execute(
                        select(models.Report).filter(models.Report.id == report_id)
                    )
                    report = result.scalars().first()
                    if report:
                        report.status = "failed"
                        report.error = str(exc)
                        await db.commit()

                channel = await get_channel()
                dlq_body = json.dumps(
                    {
                        "event_id": event_id,
                        "type": "reports.build.failed",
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
                    routing_key="reports.build.dlq",
                )
                print(f"[report_builder] FAILED permanently report_id={report_id}")

            else:
                # Route to retry queue; use NEW event_id so idempotency allows the retry
                retry_routing_key = _RETRY_ROUTING_KEYS[attempt - 1]
                channel = await get_channel()
                retry_body = json.dumps(
                    {
                        "event_id": str(uuid.uuid4()),  # new UUID for idempotency
                        "type": "reports.build",
                        "occurred_at": datetime.utcnow().isoformat(),
                        "payload": payload,
                        "attempt": attempt + 1,
                    }
                ).encode()
                reports_retry_exchange = await channel.get_exchange("reports.retry")
                await reports_retry_exchange.publish(
                    aio_pika.Message(
                        body=retry_body,
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    ),
                    routing_key=retry_routing_key,
                )
                print(
                    f"[report_builder] RETRY scheduled report_id={report_id} "
                    f"attempt={attempt} → queue reports.retry.{retry_routing_key}"
                )


async def main() -> None:
    print(f"[report_builder] Starting — listening on {QUEUE_NAME}")

    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue(QUEUE_NAME, durable=True)
    await queue.consume(process_message)

    print("[report_builder] Ready — waiting for messages…")
    try:
        await asyncio.Future()
    except KeyboardInterrupt:
        print("[report_builder] Shutting down…")
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
