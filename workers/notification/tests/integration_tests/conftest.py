import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from src.config import PostgresSettings
from src.main import create_pool

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


async def execute(*statements: str) -> None:
    async with create_pool(PostgresSettings()) as pool:
        for statement in statements:
            await pool.execute(statement)


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    if not PostgresSettings().name.endswith("_test"):
        raise RuntimeError("Integration tests require a dedicated database named *_test")
    # infra/postgres/init creates the schema in a real database.
    asyncio.run(execute("DROP SCHEMA IF EXISTS notification CASCADE", "CREATE SCHEMA notification"))
    return Config(ALEMBIC_INI)


@pytest.fixture(scope="session")
def migrated_database(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")


@pytest_asyncio.fixture
async def pool(migrated_database: None) -> AsyncIterator[asyncpg.Pool]:
    async with create_pool(PostgresSettings()) as pool:
        await pool.execute("TRUNCATE notification.deliveries")
        yield pool
