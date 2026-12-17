import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from src.config import PostgresSettings
from src.infrastructure.postgres.tables import SCHEMA, metadata

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

# The job connects as the migrator role, which owns the tables.
database_url = PostgresSettings().url


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    # The comparison with the models covers only the schema of the Runtime.
    return type_ != "schema" or name == SCHEMA


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=metadata,
        version_table_schema=SCHEMA,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations(connection: Connection) -> None:
    # The version table lies in the same schema, so this history is independent of the one of Platform Core.
    context.configure(
        connection=connection,
        target_metadata=metadata,
        version_table_schema=SCHEMA,
        include_schemas=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
