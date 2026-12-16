import asyncio

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Row, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from platform_core.config import PostgresSettings, Settings
from platform_core.main import create_app
from platform_core.platform.db.base import Base
from platform_core.platform.db.legacy_tables import LEGACY_TABLES
from tests.integration_tests.conftest import empty_database, execute

# The last revision that user-management-service applied itself.
LAST_USER_MANAGEMENT_REVISION = "6df8a9b0c1d2"
HISTORY = [
    "0167f6ba46f8",
    "a1b2c3d4e5f6",
    "b2c3d4e5f6a7",
    "c3d4e5f6a7b8",
    "d4e5f6a7b8c9",
    "e5f6a7b8c9d0",
    "f6a7b8c9d0e1",
    "07a8b9c0d1e2",
    "18b9c0d1e2f3",
    "29c0d1e2f3a4",
    "3ac7e1b9d2f4",
    "4bd6e7f8a9b0",
    "5ce7f8a9b0c1",
    LAST_USER_MANAGEMENT_REVISION,
]


def query(statement: str) -> list[Row]:
    async def run() -> list[Row]:
        engine = create_async_engine(PostgresSettings().url)
        try:
            async with engine.connect() as connection:
                return list((await connection.execute(text(statement))).all())
        finally:
            await engine.dispose()

    return asyncio.run(run())


def schema() -> list[Row]:
    """Everything that a repeated upgrade could change, including the creation order of the objects."""
    return query(
        "SELECT c.oid, c.relname, a.attname, a.atttypid, a.attnotnull, v.version_num"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"
        " JOIN pg_attribute a ON a.attrelid = c.oid CROSS JOIN alembic_version v"
        " ORDER BY c.oid, a.attnum"
    )


def start_and_check_readiness() -> None:
    async def run() -> None:
        app = create_app(Settings())
        async with app.router.lifespan_context(app):
            await app.state.container.readiness_checks()["postgres"]()

    asyncio.run(run())


@pytest.fixture
def clean_database(migrated_database: None, alembic_config: Config):
    empty_database()
    yield
    empty_database()
    command.upgrade(alembic_config, "head")


def test_history_is_complete_and_has_one_head(alembic_config: Config) -> None:
    script = ScriptDirectory.from_config(alembic_config)
    revisions = [revision.revision for revision in script.walk_revisions()][::-1]
    assert revisions[: len(HISTORY)] == HISTORY
    assert script.get_heads() == [revisions[-1]]


def test_core_starts_on_an_empty_database(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    start_and_check_readiness()


def test_core_starts_on_a_database_that_user_management_migrated(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, LAST_USER_MANAGEMENT_REVISION)
    asyncio.run(
        execute(
            "INSERT INTO users (id, first_name, second_name, username, hashed_password, phone_number, email, role,"
            " is_blocked) VALUES (gen_random_uuid(), 'Robin', 'Sample', 'robin', 'hash', '1', 'robin@example.com',"
            " (enum_range(NULL::userrole))[1], false)"
        )
    )
    command.upgrade(alembic_config, "head")
    assert query("SELECT username FROM users") == [("robin",)]
    start_and_check_readiness()


def test_moderators_become_ordinary_users(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "90b1d2e3f4a5")
    asyncio.run(
        execute(
            *(
                "INSERT INTO users (id, first_name, second_name, username, hashed_password, phone_number, email, role,"
                f" is_blocked) VALUES (gen_random_uuid(), 'Robin', 'Sample', '{role}', 'hash', '{role}', '{role}',"
                f" '{role}', false)"
                for role in ("USER", "ADMIN", "MODERATOR")
            )
        )
    )
    command.upgrade(alembic_config, "head")
    roles = query("SELECT username, role::text FROM users ORDER BY username")
    assert roles == [("ADMIN", "ADMIN"), ("MODERATOR", "USER"), ("USER", "USER")]


def test_repeated_upgrade_changes_nothing(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    before = schema()
    command.upgrade(alembic_config, "head")
    assert schema() == before


def test_outbox_and_inbox_can_be_rolled_back(clean_database: None, alembic_config: Config) -> None:
    tables = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    command.upgrade(alembic_config, LAST_USER_MANAGEMENT_REVISION)
    before = query(tables)
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, LAST_USER_MANAGEMENT_REVISION)
    assert query(tables) == before


def test_migrations_match_the_models_of_core(migrated_database: None, alembic_config: Config) -> None:
    """Raises when autogenerate finds a difference, for example a legacy table that it would drop."""
    command.check(alembic_config)


def test_every_table_has_one_owner(migrated_database: None) -> None:
    def table_names(connection: Connection) -> set[str]:
        return set(inspect(connection).get_table_names())

    async def run() -> set[str]:
        engine = create_async_engine(PostgresSettings().url)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(table_names)
        finally:
            await engine.dispose()

    core_tables = set(Base.metadata.tables)
    assert not core_tables & LEGACY_TABLES
    assert asyncio.run(run()) == core_tables | LEGACY_TABLES | {"alembic_version"}
