import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine
from src.app.container import build_container
from src.app.storage import Storage
from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.infrastructure.mappers.core_event_mapper import CoreEventMapper
from src.infrastructure.postgres.tables import outbox_messages
from src.infrastructure.redis.client import create_redis_client
from src.main import app


@pytest.fixture(autouse=True)
def own_redis_client() -> Iterator[None]:
    create_redis_client.cache_clear()
    yield
    create_redis_client.cache_clear()


async def test_service_is_ready_with_redis_and_postgres(migrated_database: None) -> None:
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health/ready")

    assert response.json() == {"status": "ready", "checks": {"redis": "ok", "postgres": "ok"}}


async def test_usage_survives_shutdown_without_postgres_and_recovers_on_startup(
    engine: AsyncEngine, unavailable_postgres: Storage
) -> None:
    event = ModelUsageRecorded(
        event_id=uuid4(),
        occurred_at=datetime.now(UTC),
        correlation_id=uuid4(),
        workspace_id=uuid4(),
        session_id=uuid4(),
        agent="interviewer",
        provider="fake",
        model="test",
        input_tokens=42,
    )
    async with AsyncClient() as client, create_redis_client() as redis:
        writer = build_container(unavailable_postgres, redis, client).usage_writer
        writer.add(event)
        await writer.stop()

    create_redis_client.cache_clear()
    query = select(outbox_messages.c.body).where(outbox_messages.c.message_id == event.event_id)
    async with app.router.lifespan_context(app), asyncio.timeout(5):
        async with engine.connect() as connection:
            while not (rows := (await connection.scalars(query)).all()):
                await asyncio.sleep(0.05)
    assert rows == [CoreEventMapper.to_contract(event).model_dump(mode="json")]
