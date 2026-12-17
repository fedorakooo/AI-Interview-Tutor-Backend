import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from src.app.storage import Storage, postgres_storage
from src.config import PostgresSettings
from src.infrastructure.postgres.engine import create_engine
from src.infrastructure.postgres.tables import metadata

from tests.fakes.storage import in_memory_storage

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
COMPLETED_QUEUE = "assessment-completed"
# Nothing listens on this port.
CLOSED_PORT = 1


async def execute(*statements: str) -> None:
    engine = create_engine(PostgresSettings())
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    if not PostgresSettings().name.endswith("_test"):
        raise RuntimeError("Integration tests require a dedicated database named *_test")
    # infra/postgres/init creates the schema in a real database.
    asyncio.run(execute("DROP SCHEMA IF EXISTS interview CASCADE", "CREATE SCHEMA interview"))
    return Config(ALEMBIC_INI)


@pytest.fixture(scope="session")
def migrated_database(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")


@pytest_asyncio.fixture
async def engine(migrated_database: None) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(PostgresSettings())
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {', '.join(metadata.tables)}"))
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def postgres(engine: AsyncEngine) -> Storage:
    return postgres_storage(engine, COMPLETED_QUEUE)


@pytest.fixture
def fake() -> Storage:
    return in_memory_storage()


@pytest_asyncio.fixture
async def unavailable_postgres() -> AsyncIterator[Storage]:
    storage = postgres_storage(
        create_engine(PostgresSettings(host="localhost", port=CLOSED_PORT, timeout_seconds=2)), COMPLETED_QUEUE
    )
    yield storage
    await storage.close()


@pytest.fixture
def unavailable_fake() -> Storage:
    return in_memory_storage(unavailable=True)


@pytest.fixture(params=["fake", "postgres"])
def storage(request: pytest.FixtureRequest) -> Storage:
    return request.getfixturevalue(request.param)


@pytest.fixture(params=["fake", "postgres"])
def unavailable_storage(request: pytest.FixtureRequest) -> Storage:
    return request.getfixturevalue(f"unavailable_{request.param}")
