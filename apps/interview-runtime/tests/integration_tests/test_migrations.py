import asyncio

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from src.config import PostgresSettings
from src.infrastructure.postgres.engine import create_engine
from src.infrastructure.postgres.tables import metadata


async def table_names() -> set[str]:
    engine = create_engine(PostgresSettings())
    try:
        async with engine.connect() as connection:
            rows = await connection.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'interview'"))
            return set(rows)
    finally:
        await engine.dispose()


def test_migrations_can_be_repeated_and_undone(migrated_database: None, alembic_config: Config) -> None:
    tables = {table.name for table in metadata.tables.values()}

    command.upgrade(alembic_config, "head")
    assert asyncio.run(table_names()) == {"alembic_version", *tables}
    command.downgrade(alembic_config, "base")
    assert asyncio.run(table_names()) == {"alembic_version"}
    command.upgrade(alembic_config, "head")


def test_migrations_match_the_models(migrated_database: None, alembic_config: Config) -> None:
    command.check(alembic_config)
