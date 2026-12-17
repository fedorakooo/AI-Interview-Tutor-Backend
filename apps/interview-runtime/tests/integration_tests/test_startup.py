from collections.abc import Iterator
from typing import NoReturn

import pytest
from httpx import ASGITransport, AsyncClient
from src.app import storage as storage_module
from src.config import settings
from src.infrastructure.redis.client import create_redis_client
from src.main import app


@pytest.fixture(autouse=True)
def own_redis_client() -> Iterator[None]:
    create_redis_client.cache_clear()
    yield
    create_redis_client.cache_clear()


@pytest.mark.parametrize(
    ("backend", "name", "unused_client"),
    [("postgres", "postgres", "AsyncIOMotorClient"), ("mongo", "mongodb", "create_engine")],
)
async def test_service_starts_with_only_the_database_in_use(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch, backend: str, name: str, unused_client: str
) -> None:
    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError(f"{unused_client} must not be created")

    monkeypatch.setattr(storage_module, unused_client, forbidden)
    monkeypatch.setattr(settings, "journal_backend", backend)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health/ready")

    assert response.json() == {"status": "ready", "checks": {"redis": "ok", name: "ok"}}
