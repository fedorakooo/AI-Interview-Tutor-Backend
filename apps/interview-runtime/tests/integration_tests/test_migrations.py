import asyncio
import json
from uuid import UUID, uuid4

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


NEW_ID, OLD_ID, ERASED_ID, UNSTARTED_ID = (uuid4() for _ in range(4))


async def seed_both_paths() -> None:
    """The state before revision 0004: a session of Core, one of the hiring flow, an erased and an unstarted one."""
    engine = create_engine(PostgresSettings())
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE interview.session_events, interview.sessions, interview.outbox_messages")
            )
            for session_id, workspace_id, is_erased in (
                (NEW_ID, uuid4(), False),
                (OLD_ID, None, False),
                (ERASED_ID, None, True),
                (UNSTARTED_ID, None, False),
            ):
                await connection.execute(
                    text(
                        "INSERT INTO interview.sessions (session_id, workspace_id, erased_at)"
                        " VALUES (:id, :workspace_id, CASE WHEN :is_erased THEN now() END)"
                    ),
                    {"id": session_id, "workspace_id": workspace_id, "is_erased": is_erased},
                )
            for session_id in (NEW_ID, OLD_ID):
                await connection.execute(
                    text(
                        "INSERT INTO interview.session_events"
                        " (session_id, seq, event_id, event_type, schema_version, payload, occurred_at)"
                        " VALUES (:id, 1, gen_random_uuid(), 'session_started', 1, '{}', now())"
                    ),
                    {"id": session_id},
                )
                await connection.execute(
                    text("INSERT INTO interview.assessments (session_id, payload) VALUES (:id, '{}')"),
                    {"id": session_id},
                )
            for message_type in ("AssessmentCompleted", "interview.completed"):
                await connection.execute(
                    text(
                        "INSERT INTO interview.outbox_messages (message_id, message_type, exchange, routing_key, body)"
                        " VALUES (gen_random_uuid(), :type, '', :type, CAST(:body AS jsonb))"
                    ),
                    {"type": message_type, "body": json.dumps({})},
                )
    finally:
        await engine.dispose()


async def column(query: str) -> set[UUID | str]:
    engine = create_engine(PostgresSettings())
    try:
        async with engine.connect() as connection:
            return set(await connection.scalars(text(query)))
    finally:
        await engine.dispose()


def test_only_the_data_of_the_hiring_flow_is_deleted(migrated_database: None, alembic_config: Config) -> None:
    command.downgrade(alembic_config, "0003")
    asyncio.run(seed_both_paths())

    command.upgrade(alembic_config, "head")

    assert asyncio.run(column("SELECT session_id FROM interview.session_events")) == {NEW_ID}
    # The row of an erased session still refuses late writes.
    assert asyncio.run(column("SELECT session_id FROM interview.sessions")) == {NEW_ID, ERASED_ID, UNSTARTED_ID}
    assert asyncio.run(column("SELECT message_type FROM interview.outbox_messages")) == {"interview.completed"}
    assert not {"assessments", "assessment_reviews", "feedback"} & asyncio.run(table_names())
