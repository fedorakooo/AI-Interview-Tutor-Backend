from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Row, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine
from src.app.storage import Storage
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.session_completed import SessionCompleted
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.report_errors import ReportNotReadyError
from src.infrastructure.mappers.assessment_completed_mapper import AssessmentCompletedMapper
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.postgres.tables import outbox_messages, sessions

from tests.fakes.builders import build_context
from tests.fakes.stack import FakeStack
from tests.integration_tests.conftest import COMPLETED_QUEUE
from tests.integration_tests.samples import NOW, completion, feedback, journal, report, review, send, write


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
    assert context.workspace_id is not None
    assert created.connection_epoch == updated.connection_epoch == epoch
    assert updated.created_at == created.created_at
    assert updated.updated_at > created.updated_at


async def test_session_of_the_old_path_has_no_workspace(postgres: Storage, engine: AsyncEngine) -> None:
    event = journal(uuid4())[0]
    await write(postgres, event)

    row = await session_row(engine, event.session_id)

    assert row is not None and row.workspace_id is None


async def test_zero_character_is_replaced_by_one_character(postgres: Storage) -> None:
    event = next(event for event in journal(uuid4()) if isinstance(event, CandidateMessage))
    await write(postgres, replace(event, text="before\x00after"))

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
    await send(postgres, event)

    async with engine.connect() as connection:
        [message] = (await connection.execute(select(outbox_messages))).all()

    assert (message.message_id, message.message_type) == (event.event_id, "AssessmentCompleted")
    assert (message.exchange, message.routing_key) == ("", COMPLETED_QUEUE)
    assert message.body == AssessmentCompletedMapper.to_contract(event).model_dump(mode="json")
    assert (message.attempts, message.last_error, message.published_at) == (0, None, None)


async def test_failed_attempt_is_counted_and_postpones_the_next_one(postgres: Storage, engine: AsyncEngine) -> None:
    outbox = postgres.completion_outbox
    event, other = completion(), completion()
    await send(postgres, event, other)

    for _ in range(12):
        await outbox.mark_failed(event.event_id, "ConnectionError")

    async with engine.begin() as connection:
        query = select(outbox_messages).where(outbox_messages.c.message_id == event.event_id)
        row = (await connection.execute(query)).one()
        now = await connection.scalar(select(func.now()))
    assert now is not None
    assert (row.attempts, row.last_error, row.published_at) == (12, "ConnectionError", None)
    assert timedelta(minutes=4) < row.next_attempt_at - now <= timedelta(minutes=5)
    assert await outbox.list_pending(10) == [other]

    async with engine.begin() as connection:
        await connection.execute(update(outbox_messages).values(next_attempt_at=func.now()))
    assert await outbox.list_pending(10) == [event, other]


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
    assert await postgres.completion_outbox.list_pending(10) == [message]


async def test_report_and_feedback_that_finish_after_the_erasure_are_not_stored(postgres: Storage) -> None:
    session_id = uuid4()
    await write(postgres, journal(session_id)[0])
    await postgres.session_data.erase(session_id)

    await postgres.assessments.save(report(session_id))
    await postgres.assessments.add_review(session_id, "databases", review("Checked"))
    assert await postgres.feedback.append(feedback(session_id, 1)) is False

    assert await postgres.assessments.get(session_id) is None
    assert await postgres.assessments.list_reviews(session_id) == {}
    assert await postgres.feedback.latest(session_id) is None


@pytest.mark.parametrize("generating_feedback", [False, True])
async def test_generated_content_cannot_be_returned_after_erasure(
    postgres: Storage, monkeypatch: pytest.MonkeyPatch, generating_feedback: bool
) -> None:
    stack = FakeStack(storage=postgres)
    session_id = stack.context.session_id
    events = journal(session_id)
    completed = next(index for index, event in enumerate(events) if isinstance(event, SessionCompleted))
    await write(postgres, *events[: completed + 1])
    if generating_feedback:
        read = stack.container.candidate_feedback_service.get
    else:
        read = stack.container.assessment_report_service.get_overview

    async def erase_during_write(_: object) -> str | None:
        await postgres.session_data.erase(session_id)
        return "Thank you for taking part." if generating_feedback else None

    generate = AsyncMock(side_effect=erase_during_write)
    writer = stack.feedback_writer if generating_feedback else stack.text_writer
    monkeypatch.setattr(writer, "write", generate)

    with pytest.raises(ReportNotReadyError):
        await read(session_id)

    generate.assert_awaited_once()
    assert await postgres.events.list_events(session_id) == []
    assert await postgres.assessments.get(session_id) is None
    assert await postgres.feedback.latest(session_id) is None
