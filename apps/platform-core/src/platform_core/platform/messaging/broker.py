import asyncio
import contextlib

import aio_pika
from aio_pika.abc import AbstractConnection

from platform_core.config import RabbitMQSettings


class BrokerConnection:
    """The RabbitMQ connection that the whole process shares. It opens on the first use and again after a failure."""

    def __init__(self, settings: RabbitMQSettings, connect_timeout_seconds: float = 5.0) -> None:
        self._settings = settings
        self._connect_timeout_seconds = connect_timeout_seconds
        self._connection: AbstractConnection | None = None
        self._lock = asyncio.Lock()

    async def get(self) -> AbstractConnection:
        async with self._lock:
            # A connection that the broker dropped is not "closed" for aio-pika, so "connected" is checked as well.
            if self._connection is None or self._connection.is_closed or not self._connection.connected.is_set():
                await self._close()
                self._connection = await aio_pika.connect(
                    host=self._settings.host,
                    port=self._settings.port,
                    login=self._settings.user,
                    password=self._settings.password.get_secret_value(),
                    timeout=self._connect_timeout_seconds,
                    heartbeat=30,
                )
            return self._connection

    async def check(self) -> None:
        """Make a round trip to the broker, because a dead connection can still look open."""
        channel = await (await self.get()).channel()
        await channel.close()

    async def close(self) -> None:
        async with self._lock:
            await self._close()

    async def _close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.close()
