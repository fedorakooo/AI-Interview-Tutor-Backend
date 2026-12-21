import aio_pika
from aio_pika.abc import AbstractConnection

from src.config import RabbitMQSettings


async def connect(settings: RabbitMQSettings) -> AbstractConnection:
    return await aio_pika.connect(
        host=settings.host,
        port=settings.port,
        login=settings.user,
        password=settings.password.get_secret_value(),
        timeout=5,
        heartbeat=30,
    )
