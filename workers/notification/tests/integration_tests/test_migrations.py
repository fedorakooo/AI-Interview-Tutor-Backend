import asyncio

import asyncpg
from alembic import command
from alembic.config import Config
from src.config import PostgresSettings
from src.main import create_pool


def test_migrations_can_be_repeated_and_undone(migrated_database: None, alembic_config: Config) -> None:
    async def tables() -> set[str]:
        async with create_pool(PostgresSettings()) as pool:
            rows = await pool.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'notification'")
            return {row["tablename"] for row in rows}

    command.upgrade(alembic_config, "head")
    assert asyncio.run(tables()) == {"alembic_version", "deliveries"}
    command.downgrade(alembic_config, "base")
    assert asyncio.run(tables()) == {"alembic_version"}
    command.upgrade(alembic_config, "head")


async def test_journal_has_no_place_for_content(pool: asyncpg.Pool) -> None:
    rows = await pool.fetch(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'notification' AND table_name = 'deliveries'"
    )
    assert {row["column_name"] for row in rows} == {
        "message_id",
        "template",
        "status",
        "attempts",
        "error_code",
        "created_at",
        "updated_at",
        "sent_at",
    }
