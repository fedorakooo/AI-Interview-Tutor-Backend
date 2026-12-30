import json
from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from aio_pika.abc import AbstractQueue
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from platform_core.main import create_app
from platform_core.platform.messaging.broker import BrokerConnection
from tests.integration_tests.identity.conftest import Identity, clear, profile, running_identity
from tests.integration_tests.messaging.conftest import wait_until
from tests.integration_tests.tcp_proxy import TcpProxy


@pytest_asyncio.fixture
async def worker_queue(settings: Settings) -> AsyncIterator[AbstractQueue]:
    """The queue that the notification worker reads."""
    broker = BrokerConnection(settings.rabbitmq)
    channel = await (await broker.get()).channel()
    queue = await channel.declare_queue("test.identity.send-email", durable=True)
    await queue.purge()
    yield queue
    await queue.delete(if_unused=False, if_empty=False)
    await broker.close()


@pytest_asyncio.fixture
async def offline_broker(settings: Settings) -> AsyncIterator[TcpProxy]:
    # Keep the restored connection alive until the app has stopped its consumers.
    async with TcpProxy(settings.rabbitmq.host, settings.rabbitmq.port) as proxy:
        await proxy.stop()
        yield proxy


async def test_signup_succeeds_without_rabbitmq_and_the_email_leaves_later(
    settings: Settings, engine: AsyncEngine, worker_queue: AbstractQueue, offline_broker: TcpProxy
) -> None:
    await clear(engine)
    settings.rabbitmq.host, settings.rabbitmq.port = "127.0.0.1", offline_broker.port
    settings.rabbitmq.send_email_queue_name = worker_queue.name
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://core") as client,
    ):
        identity = Identity(client, engine)
        response = await client.post("/api/v1/auth/signup", json=profile())
        assert response.status_code == 201
        [stored] = await identity.emails()
        assert "?token=" in stored["params"]["link"]
        assert await worker_queue.get(fail=False) is None

        async def is_published() -> bool:
            return bool(await identity.query("SELECT 1 FROM outbox_messages WHERE published_at IS NOT NULL"))

        await offline_broker.start()
        await wait_until(is_published)
        message = await worker_queue.get(no_ack=True)
        assert message is not None
        assert json.loads(message.body) == stored
        assert message.expiration is not None and 0 < message.expiration <= 24 * 60 * 60
        # The link is a secret, so only the fact of the publication stays.
        assert await identity.emails() == [{}]
    await clear(engine)


async def test_expired_link_is_deleted_while_rabbitmq_is_down(
    settings: Settings, engine: AsyncEngine, offline_broker: TcpProxy
) -> None:
    async with running_identity(settings, engine) as identity:
        await identity.sign_up("robin")
        await identity.sign_up("sparrow")
        await identity.query(
            "UPDATE outbox_messages SET secret_expires_at = now() WHERE body ->> 'to' = 'robin@example.com'"
        )
        settings.rabbitmq.host, settings.rabbitmq.port = "127.0.0.1", offline_broker.port
        app = create_app(settings)

        async def is_deleted() -> bool:
            return [item["to"] for item in await identity.emails()] == ["sparrow@example.com"]

        async with app.router.lifespan_context(app):
            await wait_until(is_deleted)


async def test_links_are_kept_no_longer_than_they_work(identity: Identity) -> None:
    await identity.sign_up()
    await identity.client.post("/api/v1/auth/reset-password", data={"email": "robin@example.com"})
    lifetimes = await identity.query(
        "SELECT round(extract(epoch FROM secret_expires_at - created_at) / 60), "
        "(body ->> 'expires_at')::timestamptz = secret_expires_at FROM outbox_messages ORDER BY id"
    )
    assert [int(row[0]) for row in lifetimes] == [24 * 60, 30]
    assert all(row[1] for row in lifetimes)
