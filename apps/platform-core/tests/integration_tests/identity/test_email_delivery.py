import json
from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from aio_pika.abc import AbstractQueue
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from platform_core.main import create_app
from platform_core.platform.messaging.broker import BrokerConnection
from tests.integration_tests.identity.conftest import Identity, clear, profile
from tests.integration_tests.messaging.conftest import wait_until
from tests.integration_tests.tcp_proxy import TcpProxy


@pytest_asyncio.fixture
async def worker_queue(settings: Settings) -> AsyncIterator[AbstractQueue]:
    """The queue that the notification worker reads."""
    broker = BrokerConnection(settings.rabbitmq)
    channel = await (await broker.get()).channel()
    queue = await channel.declare_queue("test.identity.email-verify", durable=True)
    await queue.purge()
    yield queue
    await queue.delete(if_unused=False, if_empty=False)
    await broker.close()


async def test_signup_succeeds_without_rabbitmq_and_the_email_leaves_later(
    settings: Settings, engine: AsyncEngine, worker_queue: AbstractQueue
) -> None:
    await clear(engine)
    proxy = TcpProxy(settings.rabbitmq.host, settings.rabbitmq.port)
    await proxy.start()
    await proxy.stop()
    settings.rabbitmq.host, settings.rabbitmq.port = "127.0.0.1", proxy.port
    settings.rabbitmq.email_verify_queue_name = worker_queue.name
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=transport, base_url="http://core"
    ) as client:
        identity = Identity(client, engine)
        response = await client.post("/api/v1/auth/signup", json=profile())
        assert response.status_code == 201
        [stored] = await identity.emails()
        assert "?token=" in stored["body"]
        assert await worker_queue.get(fail=False) is None

        async def is_published() -> bool:
            return bool(await identity.query("SELECT 1 FROM outbox_messages WHERE published_at IS NOT NULL"))

        async with proxy:
            await wait_until(is_published)
            message = await worker_queue.get(no_ack=True)
            assert message is not None
            assert json.loads(message.body) == stored
            # The link is a secret, so only the fact of the publication stays.
            assert await identity.emails() == [{}]
    await clear(engine)
