import asyncio
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path

import bcrypt
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from platform_core.config import ExtensionSettings, PostgresServiceSettings, PostgresSettings, Settings
from platform_core.migrate import add_extension_migrations
from platform_core.platform.db.engine import create_engine, create_session_factory
from platform_core.platform.extensions import load_extensions

# The roles of the application, with the passwords of .env.example.
APP_ROLE = "core_app"
SERVICE_ROLE = "core_service"
CREATE_ROLE = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
        CREATE ROLE {role} LOGIN PASSWORD '{role}';
    END IF;
END $$
"""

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
    asyncio.run(
        execute(
            "DROP SCHEMA public CASCADE",
            "CREATE SCHEMA public",
            *(CREATE_ROLE.format(role=role) for role in (APP_ROLE, SERVICE_ROLE)),
            # The same rights as in infra/postgres/init. The migrations give the service role its own.
            f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public"
            f" GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}",
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}",
        )
    )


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


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """Run the application with its real roles, so row-level security applies to it."""
    return settings.model_copy(
        update={
            "postgres": PostgresSettings(user=APP_ROLE, password=SecretStr(APP_ROLE)),
            "postgres_service": PostgresServiceSettings(user=SERVICE_ROLE, password=SecretStr(SERVICE_ROLE)),
        }
    )


@pytest_asyncio.fixture
async def engine(migrated_database: None) -> AsyncIterator[AsyncEngine]:
    """The connection of the test itself. It owns the tables and sees all rows."""
    engine = create_engine(PostgresSettings())
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(engine)
