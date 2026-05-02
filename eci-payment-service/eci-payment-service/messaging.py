"""
Shared RabbitMQ publisher utility.
Drop this file into any service that needs to publish notification events.
Uses a synchronous pika connection (fire-and-forget) so it works inside
regular FastAPI route handlers without requiring async refactoring.
"""
import os
import json
import time
import structlog
import pika

log = structlog.get_logger()

RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
QUEUE_NAME   = "eci_notifications"


def _get_connection():
    params = pika.URLParameters(RABBITMQ_URL)
    params.connection_attempts = 3
    params.retry_delay = 2
    return pika.BlockingConnection(params)


def publish_event(event_type: str, recipient_id: int, payload: dict) -> bool:
    """
    Publish a notification event to RabbitMQ.
    Returns True on success, False on failure (non-blocking — never raises).
    """
    message = json.dumps({
        "event_type":   event_type,
        "recipient_id": recipient_id,
        "payload":      payload,
    })
    for attempt in range(3):
        try:
            conn    = _get_connection()
            channel = conn.channel()
            channel.queue_declare(queue=QUEUE_NAME, durable=True)
            channel.basic_publish(
                exchange="",
                routing_key=QUEUE_NAME,
                body=message,
                properties=pika.BasicProperties(delivery_mode=2),  # persistent
            )
            conn.close()
            log.info("event_published", event_type=event_type, recipient_id=recipient_id)
            return True
        except Exception as e:
            wait = 2 ** attempt
            log.warning("rabbitmq_publish_failed", attempt=attempt + 1, error=str(e), retry_in=wait)
            time.sleep(wait)
    log.error("rabbitmq_publish_gave_up", event_type=event_type)
    return False
