import asyncio
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path

import bcrypt
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from platform_core.config import ExtensionSettings, PostgresSettings, Settings
from platform_core.migrate import add_extension_migrations
from platform_core.platform.db.engine import create_engine, create_session_factory
from platform_core.platform.extensions import load_extensions

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each test user signs up and logs in. Keep real salts and verification at a lower test cost.
    monkeypatch.setattr(bcrypt, "gensalt", partial(bcrypt.gensalt, rounds=4))


async def execute(*statements: str) -> None:
    engine = create_async_engine(PostgresSettings().url)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


def empty_database() -> None:
    name = PostgresSettings().name
    if not name.endswith("_test"):
        raise RuntimeError("Integration tests require a dedicated database named *_test")
    asyncio.run(execute("DROP SCHEMA public CASCADE", "CREATE SCHEMA public"))


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    config = Config(ALEMBIC_INI)
    # The repository of an extension runs these tests too, with the extension in its configuration.
    add_extension_migrations(config, load_extensions(ExtensionSettings().extensions))
    return config


@pytest.fixture(scope="session")
def migrated_database(alembic_config: Config) -> None:
    empty_database()
    command.upgrade(alembic_config, "heads")


@pytest_asyncio.fixture
async def engine(settings: Settings, migrated_database: None) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(settings.postgres)
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(engine)
