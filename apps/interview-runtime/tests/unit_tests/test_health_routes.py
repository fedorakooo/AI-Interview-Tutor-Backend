from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from src.main import app


@pytest.mark.asyncio
async def test_health_route_and_removed_legacy_routes():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        for path in ("/", "/static/interview_client.html", "/api/v1/interview/sessions", "/metrics"):
            assert (await client.get(path)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["postgres", "mongodb"])
async def test_readiness_checks_redis_and_the_storage_in_use(monkeypatch, name):
    redis = SimpleNamespace(ping=AsyncMock(return_value=True))
    storage = SimpleNamespace(name=name, ping=AsyncMock())
    monkeypatch.setattr(app.state, "redis_client", redis, raising=False)
    monkeypatch.setattr(app.state, "storage", storage, raising=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health/ready")
        assert response.status_code == 200
        assert response.json()["checks"] == {"redis": "ok", name: "ok"}

        storage.ping.side_effect = ConnectionError("storage down")
        response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["checks"] == {"redis": "ok", name: "unavailable"}
        storage.ping.side_effect = None

        redis.ping.return_value = False
        response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["checks"]["redis"] == "unavailable"

        redis.ping.side_effect = ConnectionError("redis down")
        assert (await client.get("/health/ready")).status_code == 503
