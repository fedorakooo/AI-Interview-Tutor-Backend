from collections.abc import Iterator

import pytest
from httpx import ASGITransport, AsyncClient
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
