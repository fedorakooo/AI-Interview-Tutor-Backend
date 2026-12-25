import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import Row, event, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine
from src.app.storage import Storage
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.session_started import SessionStarted
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.postgres.tables import outbox_messages, sessions

from tests.fakes.builders import build_context
from tests.integration_tests.samples import completion, journal, pending, send, write


async def session_row(engine: AsyncEngine, session_id: UUID) -> Row | None:
    async with engine.connect() as connection:
        return (await connection.execute(select(sessions).where(sessions.c.session_id == session_id))).one_or_none()


async def test_a_repeated_burst_opens_no_new_connections(engine: AsyncEngine) -> None:
    opened: list[object] = []
    event.listen(engine.sync_engine, "connect", lambda connection, _: opened.append(connection))

    async def query() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT pg_sleep(0.05)"))

    await asyncio.gather(*(query() for _ in range(30)))
    after_first_burst = len(opened)
    await asyncio.gather(*(query() for _ in range(30)))

    assert after_first_burst > 1
    assert len(opened) == after_first_burst


async def test_events_of_a_session_are_found_through_the_index(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO interview.sessions (session_id) SELECT gen_random_uuid() FROM generate_series(1, 200)")
        )
        await connection.execute(
            text(
                "INSERT INTO interview.session_events"
                " (session_id, seq, event_id, event_type, schema_version, payload, occurred_at)"
                " SELECT s.session_id, n, gen_random_uuid(), 'session_paused', 1, '{\"reason\": \"disconnect\"}', now()"
                " FROM interview.sessions s CROSS JOIN generate_series(1, 50) n"
            )
        )
        await connection.execute(text("ANALYZE interview.session_events"))
        session_id = await connection.scalar(select(sessions.c.session_id).limit(1))
        assert session_id is not None
        query = InterviewEventRepository.select_events(session_id).compile(
            dialect=engine.dialect, compile_kwargs={"literal_binds": True}
        )
        plan = "\n".join((await connection.exec_driver_sql(f"EXPLAIN {query}")).scalars())

    assert "session_events_pkey" in plan, plan
    assert "Seq Scan" not in plan, plan


async def test_connection_creates_the_session_and_the_start_event_sets_its_workspace(
    postgres: Storage, engine: AsyncEngine
) -> None:
    context = build_context(kind="corporate")
    started, following = journal(context.session_id)[:2]
    assert isinstance(started, SessionStarted)

    epoch = await postgres.events.claim_epoch(context.session_id)
    created = await session_row(engine, context.session_id)
    await postgres.events.append_many(context.session_id, epoch, [replace(started, context=context)])
    await postgres.events.append_many(context.session_id, epoch, [following])
    updated = await session_row(engine, context.session_id)

    assert created is not None and updated is not None
    assert (created.workspace_id, updated.workspace_id) == (None, context.workspace_id)
    assert created.connection_epoch == updated.connection_epoch == epoch
    assert updated.created_at == created.created_at
    assert updated.updated_at > created.updated_at


async def test_zero_character_is_replaced_by_one_character(postgres: Storage) -> None:
    event = next(event for event in journal(uuid4()) if isinstance(event, CandidateMessage))
    await write(postgres, replace(event, text="before\x00after"))

    assert await postgres.events.list_events(event.session_id) == [replace(event, text="before\ufffdafter")]


async def test_event_for_core_is_stored_as_a_message(postgres: Storage, engine: AsyncEngine) -> None:
    event = completion()
    await send(postgres, event)

    async with engine.connect() as connection:
        [message] = (await connection.execute(select(outbox_messages))).all()

    assert (message.message_id, message.message_type) == (event.event_id, "interview.completed")
    assert (message.exchange, message.routing_key) == ("platform.events", "interview.completed")
    assert (message.attempts, message.last_error, message.published_at) == (0, None, None)


async def test_failed_attempt_is_counted_and_postpones_the_next_one(postgres: Storage, engine: AsyncEngine) -> None:
    outbox = postgres.event_outbox
    event, other = completion(), completion()
    await send(postgres, event, other)
    message_id = (await outbox.list_pending(1))[0].id

    for _ in range(12):
        await outbox.mark_failed(message_id, "ConnectionError")

    async with engine.begin() as connection:
        query = select(outbox_messages).where(outbox_messages.c.message_id == event.event_id)
        row = (await connection.execute(query)).one()
        now = await connection.scalar(select(func.now()))
    assert now is not None
    assert (row.attempts, row.last_error, row.published_at) == (12, "ConnectionError", None)
    assert timedelta(minutes=4) < row.next_attempt_at - now <= timedelta(minutes=5)
    assert await pending(postgres) == [other.event_id]

    async with engine.begin() as connection:
        await connection.execute(update(outbox_messages).values(next_attempt_at=func.now()))
    assert await pending(postgres) == [event.event_id, other.event_id]


async def test_erasure_keeps_only_the_mark_of_the_session_and_its_message(
    postgres: Storage, engine: AsyncEngine
) -> None:
    context = build_context(kind="corporate")
    started = journal(context.session_id)[0]
    assert isinstance(started, SessionStarted)
    message = replace(completion(), session_id=context.session_id)
    epoch = await postgres.events.claim_epoch(context.session_id)
    await postgres.events.append_many(context.session_id, epoch, [replace(started, context=context)], [message])

    await postgres.session_data.erase(context.session_id)
    first = await session_row(engine, context.session_id)
    await postgres.session_data.erase(context.session_id)
    second = await session_row(engine, context.session_id)

    assert first is not None and second is not None
    assert first.erased_at is not None and first.erased_at == second.erased_at
    assert first.workspace_id is None
    assert await pending(postgres) == [message.event_id]
