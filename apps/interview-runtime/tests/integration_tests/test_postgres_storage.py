from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Row, select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from src.app.storage import Storage
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.session_errors import EventSeqConflictError
from src.infrastructure.mappers.assessment_completed_mapper import AssessmentCompletedMapper
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.postgres.tables import outbox_messages, sessions

from tests.fakes.builders import build_context
from tests.integration_tests.conftest import COMPLETED_QUEUE
from tests.integration_tests.samples import NOW, completion, journal, review


async def session_row(engine: AsyncEngine, session_id: UUID) -> Row | None:
    async with engine.connect() as connection:
        return (await connection.execute(select(sessions).where(sessions.c.session_id == session_id))).one_or_none()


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


async def test_first_event_creates_the_session_and_later_ones_keep_its_workspace(
    postgres: Storage, engine: AsyncEngine
) -> None:
    context = build_context(kind="corporate")
    started, following = journal(context.session_id)[:2]
    assert isinstance(started, SessionStarted)

    await postgres.events.append(replace(started, context=context))
    created = await session_row(engine, context.session_id)
    await postgres.events.append(following)
    updated = await session_row(engine, context.session_id)

    assert created is not None and updated is not None
    assert created.workspace_id == updated.workspace_id == context.workspace_id is not None
    assert created.connection_epoch == updated.connection_epoch == 0
    assert updated.created_at == created.created_at
    assert updated.updated_at > created.updated_at


async def test_session_of_the_old_path_has_no_workspace(postgres: Storage, engine: AsyncEngine) -> None:
    event = journal(uuid4())[0]
    await postgres.events.append(event)

    row = await session_row(engine, event.session_id)

    assert row is not None and row.workspace_id is None


async def test_refused_event_leaves_no_session(postgres: Storage, engine: AsyncEngine) -> None:
    event = journal(uuid4())[0]
    await postgres.events.append(event)
    repeated = replace(event, session_id=uuid4())

    with pytest.raises(EventSeqConflictError):
        await postgres.events.append(repeated)

    assert await session_row(engine, repeated.session_id) is None


async def test_zero_character_is_replaced_by_one_character(postgres: Storage) -> None:
    event = next(event for event in journal(uuid4()) if isinstance(event, CandidateMessage))
    await postgres.events.append(replace(event, text="before\x00after"))

    assert await postgres.events.list_events(event.session_id) == [replace(event, text="before\ufffdafter")]


async def test_reviews_keep_microseconds_and_the_order_of_equal_times(postgres: Storage) -> None:
    session_id = uuid4()
    entries = [replace(review(str(number)), created_at=NOW) for number in range(3)]
    for entry in (replace(review("later"), created_at=NOW + timedelta(microseconds=1)), *entries):
        await postgres.assessments.add_review(session_id, "databases", entry)

    stored = (await postgres.assessments.list_reviews(session_id))["databases"]

    assert [entry.comment for entry in stored] == ["0", "1", "2", "later"]
    assert stored[:3] == entries


async def test_completion_is_a_general_message_for_the_queue(postgres: Storage, engine: AsyncEngine) -> None:
    event = completion()
    await postgres.completion_outbox.enqueue(event)

    async with engine.connect() as connection:
        [message] = (await connection.execute(select(outbox_messages))).all()

    assert (message.message_id, message.message_type) == (event.event_id, "AssessmentCompleted")
    assert (message.exchange, message.routing_key) == ("", COMPLETED_QUEUE)
    assert message.body == AssessmentCompletedMapper.to_contract(event).model_dump(mode="json")
    assert (message.attempts, message.last_error, message.published_at) == (0, None, None)


async def test_erasure_removes_the_session_and_keeps_its_message(postgres: Storage, engine: AsyncEngine) -> None:
    message = completion()
    await postgres.events.append(journal(message.session_id)[0])
    await postgres.completion_outbox.enqueue(message)

    await postgres.session_data.erase(message.session_id)

    assert await session_row(engine, message.session_id) is None
    assert await postgres.completion_outbox.list_pending(10) == [message]
