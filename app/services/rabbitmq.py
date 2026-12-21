import json
import uuid
from datetime import datetime

import aio_pika

from ..core.config import TRASH_TTL_MS

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"

_connection = None
_channel = None


async def get_channel() -> aio_pika.Channel:
    """Get or create a shared RabbitMQ channel."""
    global _connection, _channel
    if _connection is None or _connection.is_closed:
        _connection = await aio_pika.connect_robust(RABBITMQ_URL)
        _channel = await _connection.channel()
        await _setup_topology(_channel)
    return _channel


async def _setup_topology(channel: aio_pika.Channel) -> None:
    """Declare all exchanges and queues.  Safe to call repeatedly."""

    # --- clicks ---
    clicks_exchange = await channel.declare_exchange(
        "snip.clicks", aio_pika.ExchangeType.DIRECT, durable=True
    )
    clicks_queue = await channel.declare_queue("clicks.write", durable=True)
    await clicks_queue.bind(clicks_exchange, routing_key="")
    await channel.declare_queue("clicks.write.dlq", durable=True)

    # --- events (topic: one publish, many consumers) ---
    events_exchange = await channel.declare_exchange(
        "snip.events", aio_pika.ExchangeType.TOPIC, durable=True
    )

    # email.send — needs x-max-priority: 10 for AC21
    # If the queue already exists without priority, delete via management API first.
    try:
        email_queue = await channel.declare_queue(
            "email.send", durable=True, arguments={"x-max-priority": 10}
        )
    except Exception:
        # Queue exists with incompatible args; delete via management API and re-declare.
        try:
            import urllib.request
            import base64
            req = urllib.request.Request(
                "http://localhost:15672/api/queues/%2F/email.send",
                method="DELETE",
            )
            req.add_header(
                "Authorization",
                "Basic " + base64.b64encode(b"guest:guest").decode(),
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception:
            pass
        # Reconnect channel (previous one was closed by RabbitMQ on precondition failure)
        global _connection, _channel
        _connection = await aio_pika.connect_robust(RABBITMQ_URL)
        channel = await _connection.channel()
        _channel = channel
        email_queue = await channel.declare_queue(
            "email.send", durable=True, arguments={"x-max-priority": 10}
        )

    for key in [
        "user.invited",
        "password.reset_requested",
        "link.shared",
        "share.expiring",
        "report.ready",
        "link.spike",
    ]:
        await email_queue.bind(events_exchange, routing_key=key)

    notify_queue = await channel.declare_queue("notify.inapp", durable=True)
    for key in [
        "link.shared",
        "share.expiring",
        "report.ready",
        "link.spike",
        "link.updated",
        "link.deleted",
    ]:
        await notify_queue.bind(events_exchange, routing_key=key)

    audit_queue = await channel.declare_queue("audit.write", durable=True)
    await audit_queue.bind(events_exchange, routing_key="#")

    # --- email retry queues (TTL → dead-letter back to email.send) ---
    email_retry_exchange = await channel.declare_exchange(
        "email.retry", aio_pika.ExchangeType.DIRECT, durable=True
    )
    eq10s = await channel.declare_queue(
        "email.retry.10s",
        durable=True,
        arguments={
            "x-message-ttl": 10_000,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "email.send",
        },
    )
    eq1m = await channel.declare_queue(
        "email.retry.1m",
        durable=True,
        arguments={
            "x-message-ttl": 60_000,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "email.send",
        },
    )
    eq10m = await channel.declare_queue(
        "email.retry.10m",
        durable=True,
        arguments={
            "x-message-ttl": 600_000,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "email.send",
        },
    )
    await eq10s.bind(email_retry_exchange, routing_key="10s")
    await eq1m.bind(email_retry_exchange, routing_key="1m")
    await eq10m.bind(email_retry_exchange, routing_key="10m")
    await channel.declare_queue("email.dlq", durable=True)

    # --- reports ---
    await channel.declare_queue("reports.build", durable=True)
    await channel.declare_queue("reports.build.dlq", durable=True)

    # report retry queues (TTL → dead-letter back to reports.build)
    reports_retry_exchange = await channel.declare_exchange(
        "reports.retry", aio_pika.ExchangeType.DIRECT, durable=True
    )
    rq30s = await channel.declare_queue(
        "reports.retry.30s",
        durable=True,
        arguments={
            "x-message-ttl": 30_000,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "reports.build",
        },
    )
    rq2m = await channel.declare_queue(
        "reports.retry.2m",
        durable=True,
        arguments={
            "x-message-ttl": 120_000,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "reports.build",
        },
    )
    rq10m = await channel.declare_queue(
        "reports.retry.10m",
        durable=True,
        arguments={
            "x-message-ttl": 600_000,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "reports.build",
        },
    )
    await rq30s.bind(reports_retry_exchange, routing_key="30s")
    await rq2m.bind(reports_retry_exchange, routing_key="2m")
    await rq10m.bind(reports_retry_exchange, routing_key="10m")

    # --- trash delay (AC22) ---
    await channel.declare_queue("trash.erase", durable=True)
    snip_delay_exchange = await channel.declare_exchange(
        "snip.delay", aio_pika.ExchangeType.DIRECT, durable=True
    )
    trash_delay_queue = await channel.declare_queue(
        "trash.delay",
        durable=True,
        arguments={
            "x-message-ttl": TRASH_TTL_MS,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "trash.erase",
        },
    )
    await trash_delay_queue.bind(snip_delay_exchange, routing_key="trash.delay")


async def publish(
    exchange_name: str,
    routing_key: str,
    payload: dict,
    priority: int = 1,
    attempt: int = 1,
) -> str:
    """Publish a message to an exchange.

    Returns the event_id so callers can track idempotency.
    Every message is wrapped in an envelope: {event_id, type, occurred_at, payload, attempt}.
    Messages are persistent (survive RabbitMQ restarts).
    """
    channel = await get_channel()

    envelope = {
        "event_id": str(uuid.uuid4()),
        "type": routing_key,
        "occurred_at": datetime.utcnow().isoformat(),
        "payload": payload,
        "attempt": attempt,
    }

    if exchange_name:
        exchange = await channel.get_exchange(exchange_name)
    else:
        exchange = channel.default_exchange

    await exchange.publish(
        aio_pika.Message(
            body=json.dumps(envelope).encode(),
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            priority=priority,
        ),
        routing_key=routing_key,
    )
    return envelope["event_id"]


async def publish_click(link_id: int, referrer: str, device: str, ip_hash: str) -> str:
    """Shortcut for the redirect route — publishes a click event."""
    return await publish(
        "snip.clicks",
        "",
        {
            "link_id": link_id,
            "referrer": referrer,
            "device": device,
            "ip_hash": ip_hash,
        },
    )


async def publish_to_trash_delay(link_id: int, link_code: str) -> None:
    """Publish a delayed erase message for AC22.

    After TRASH_TTL_MS milliseconds the message dead-letters to trash.erase
    where erase_worker permanently deletes the row (unless restored first).
    """
    channel = await get_channel()

    envelope = {
        "event_id": str(uuid.uuid4()),
        "type": "trash.erase",
        "occurred_at": datetime.utcnow().isoformat(),
        "payload": {"link_id": link_id, "link_code": link_code},
        "attempt": 1,
    }

    snip_delay_exchange = await channel.get_exchange("snip.delay")
    await snip_delay_exchange.publish(
        aio_pika.Message(
            body=json.dumps(envelope).encode(),
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        ),
        routing_key="trash.delay",
    )
