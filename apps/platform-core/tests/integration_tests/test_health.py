from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from platform_core.config import PostgresSettings, RabbitMQSettings, RedisSettings, Settings
from platform_core.main import create_app
from tests.integration_tests.tcp_proxy import TcpProxy

ALL_OK = {"postgres": "ok", "redis": "ok", "rabbitmq": "ok"}


@asynccontextmanager
async def running_core(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as client,
    ):
        yield client


async def test_core_is_ready_when_every_dependency_answers(settings: Settings, migrated_database: None) -> None:
    async with running_core(settings) as client:
        assert (await client.get("/health")).json() == {"status": "ok"}
        response = await client.get("/health/ready")
    assert (response.status_code, response.json()) == (200, {"status": "ok", "checks": ALL_OK})


@pytest.mark.parametrize("name", ["postgres", "redis", "rabbitmq"])
async def test_readiness_follows_a_dependency_that_stops_and_starts(
    settings: Settings, migrated_database: None, name: str
) -> None:
    target: PostgresSettings | RedisSettings | RabbitMQSettings = getattr(settings, name)
    async with TcpProxy(target.host, target.port) as proxy:
        proxied = target.model_copy(update={"host": "127.0.0.1", "port": proxy.port})
        async with running_core(settings.model_copy(update={name: proxied})) as client:
            assert (await client.get("/health/ready")).status_code == 200

            await proxy.stop()
            assert (await client.get("/health")).status_code == 200
            response = await client.get("/health/ready")
            assert response.status_code == 503
            assert response.json() == {"status": "unavailable", "checks": ALL_OK | {name: "unavailable"}}

            await proxy.start()
            assert (await client.get("/health/ready")).status_code == 200


async def test_core_starts_without_its_dependencies(settings: Settings) -> None:
    stopped = {
        name: getattr(settings, name).model_copy(update={"host": "127.0.0.1", "port": 1})
        for name in ("postgres", "redis", "rabbitmq")
    }
    async with running_core(settings.model_copy(update=stopped)) as client:
        assert (await client.get("/health")).status_code == 200
        response = await client.get("/health/ready")
    assert response.status_code == 503
    assert set(response.json()["checks"].values()) == {"unavailable"}
