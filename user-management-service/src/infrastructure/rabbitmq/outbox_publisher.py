from uuid import uuid4

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message
from pydantic import BaseModel
from shared_models.messaging.envelope import EventEnvelope

EVENTS_EXCHANGE = "platform.events"


class OutboxPublisher:
    """Publishes one stored message and raises when no queue took it, so the outbox keeps it for the next attempt."""

    def __init__(self, amqp_url: str) -> None:
        self._amqp_url = amqp_url

    async def publish_event(self, event: EventEnvelope) -> None:
        await self._publish(EVENTS_EXCHANGE, event.event_type, event)

    async def publish_task(self, queue: str, task: BaseModel) -> None:
        """The worker declares its queue, because only it knows the arguments."""
        await self._publish(None, queue, task)

    async def _publish(self, exchange_name: str | None, routing_key: str, body: BaseModel) -> None:
        connection = await aio_pika.connect(self._amqp_url)
        async with connection:
            channel = await connection.channel(on_return_raises=True)
            exchange = channel.default_exchange
            if exchange_name:
                exchange = await channel.declare_exchange(exchange_name, ExchangeType.TOPIC, durable=True)
            await exchange.publish(
                Message(
                    body=body.model_dump_json().encode(),
                    content_type="application/json",
                    # aio-pika matches a returned message by this id.
                    message_id=str(uuid4()),
                    delivery_mode=DeliveryMode.PERSISTENT,
                ),
                routing_key=routing_key,
                mandatory=True,
            )
