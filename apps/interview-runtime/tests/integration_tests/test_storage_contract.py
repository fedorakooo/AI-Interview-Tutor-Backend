import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from src.app.storage import Storage
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError, SessionErasedError, SessionReplacedError
from src.domain.services.core_event_builder import CoreEventBuilder
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.inactive_session import InactiveSession
from src.domain.value_objects.reply_failures import ReplyFailures

from tests.fakes.builders import build_context
from tests.fakes.harness import TEST_CV
from tests.integration_tests.samples import NOW, completion, journal, pending, write

# Every test here runs for the fake of the unit tests and for PostgreSQL.
PARALLEL_WRITES = 10


async def test_events_of_every_type_come_back_unchanged_in_the_order_of_seq(storage: Storage) -> None:
    events = journal(uuid4())
    await write(storage, *reversed(events))

    stored = await storage.events.list_events(events[0].session_id)

    assert stored == events
    assert all(event.occurred_at.utcoffset() == timedelta(0) for event in stored)


@pytest.mark.parametrize("kind", ["personal", "corporate"])
async def test_start_event_keeps_the_context(storage: Storage, kind: str) -> None:
    context = build_context(CvPolicy.REQUIRED, kind, TEST_CV)
    started = journal(context.session_id)[0]
    assert isinstance(started, SessionStarted)
    event = replace(started, context=context)

    await write(storage, event)

    assert await storage.events.list_events(context.session_id) == [event]


async def test_session_without_events_is_empty(storage: Storage) -> None:
    await write(storage, journal(uuid4())[0])

    assert await storage.events.list_events(uuid4()) == []


async def test_taken_seq_is_a_conflict_and_keeps_the_first_event(storage: Storage) -> None:
    first, second = journal(uuid4())[:2]
    await write(storage, first)

    with pytest.raises(EventSeqConflictError):
        await write(storage, replace(second, seq=first.seq))

    assert await storage.events.list_events(first.session_id) == [first]


async def test_repeated_event_id_is_a_conflict_in_every_session(storage: Storage) -> None:
    first, second = journal(uuid4())[:2]
    await write(storage, first)
    other_session_id = uuid4()

    for repeated in (
        first,
        replace(second, event_id=first.event_id),
        replace(first, session_id=other_session_id),
    ):
        with pytest.raises(EventSeqConflictError):
            await write(storage, repeated)

    assert await storage.events.list_events(first.session_id) == [first]
    assert await storage.events.list_events(other_session_id) == []


@pytest.mark.parametrize("position", [0, 1], ids=["first event", "next event"])
async def test_only_one_of_parallel_writes_of_a_seq_succeeds(storage: Storage, position: int) -> None:
    events = journal(uuid4())
    session_id = events[0].session_id
    epoch = await storage.events.claim_epoch(session_id)
    for event in events[:position]:
        await storage.events.append_many(session_id, epoch, [event])
    rivals = [replace(events[position], event_id=uuid4()) for _ in range(PARALLEL_WRITES)]

    results = await asyncio.gather(
        *(storage.events.append_many(session_id, epoch, [rival]) for rival in rivals), return_exceptions=True
    )

    assert results.count(None) == 1
    assert sum(isinstance(result, EventSeqConflictError) for result in results) == PARALLEL_WRITES - 1
    winner = rivals[results.index(None)]
    assert await storage.events.list_events(winner.session_id) == [*events[:position], winner]


async def test_events_and_a_message_are_stored_together(storage: Storage) -> None:
    started, *following = journal(uuid4())[:4]
    session_id, message = started.session_id, completion()
    epoch = await storage.events.claim_epoch(session_id)

    # A message can accompany any event, not only the end of a session.
    await storage.events.append_many(session_id, epoch, [started], [message])
    await storage.events.append_many(session_id, epoch, following)

    assert await storage.events.list_events(session_id) == [started, *following]
    assert await pending(storage) == [message.event_id]


async def test_conflict_of_one_event_stores_none_of_them(storage: Storage) -> None:
    first, second, third = journal(uuid4())[:3]
    await write(storage, first)
    epoch = await storage.events.claim_epoch(first.session_id)

    for conflict in (replace(third, seq=first.seq), replace(third, event_id=first.event_id)):
        with pytest.raises(EventSeqConflictError):
            await storage.events.append_many(first.session_id, epoch, [second, conflict], [completion()])

    assert await storage.events.list_events(first.session_id) == [first]
    assert await pending(storage) == []


async def test_epoch_grows_with_every_connection_of_a_session(storage: Storage) -> None:
    session_id = uuid4()

    epochs = await asyncio.gather(*(storage.events.claim_epoch(session_id) for _ in range(PARALLEL_WRITES)))

    assert sorted(epochs) == list(range(1, PARALLEL_WRITES + 1))
    assert await storage.events.claim_epoch(uuid4()) == 1


async def test_only_the_newest_connection_may_write(storage: Storage) -> None:
    first, second, third = journal(uuid4())[:3]
    session_id = first.session_id
    old = await storage.events.claim_epoch(session_id)
    await storage.events.append_many(session_id, old, [first])
    new = await storage.events.claim_epoch(session_id)

    with pytest.raises(SessionReplacedError):
        await storage.events.require_epoch(session_id, old)
    with pytest.raises(SessionReplacedError):
        await storage.events.append_many(session_id, old, [second], [completion()])
    await storage.events.require_epoch(session_id, new)
    await storage.events.append_many(session_id, new, [second, third])

    assert await storage.events.list_events(session_id) == [first, second, third]
    assert await pending(storage) == []


async def test_session_that_no_connection_opened_cannot_be_written(storage: Storage) -> None:
    event = journal(uuid4())[0]

    for epoch in (0, 1):
        with pytest.raises(SessionReplacedError):
            await storage.events.append_many(event.session_id, epoch, [event])

    assert await storage.events.list_events(event.session_id) == []


async def test_takeover_stops_the_writes_that_are_under_way(storage: Storage) -> None:
    events = journal(uuid4())
    session_id = events[0].session_id
    old = await storage.events.claim_epoch(session_id)
    writes = [asyncio.create_task(storage.events.append_many(session_id, old, [event])) for event in events]
    await asyncio.sleep(0)

    await storage.events.claim_epoch(session_id)
    stored = await storage.events.list_events(session_id)
    results = await asyncio.gather(*writes, return_exceptions=True)

    assert await storage.events.list_events(session_id) == stored
    assert results.count(None) == len(stored)
    assert all(result is None or isinstance(result, SessionReplacedError) for result in results)


async def test_late_write_or_connection_does_not_bring_an_erased_session_back(storage: Storage) -> None:
    first, second = journal(uuid4())[:2]
    session_id = first.session_id
    epoch = await storage.events.claim_epoch(session_id)
    await storage.events.append_many(session_id, epoch, [first])
    await storage.session_data.erase(session_id)

    for late_epoch in (epoch, epoch + 1):
        with pytest.raises(SessionErasedError):
            await storage.events.append_many(session_id, late_epoch, [second], [completion()])
    with pytest.raises(SessionErasedError):
        await storage.events.claim_epoch(session_id)

    assert await storage.events.list_events(session_id) == []
    assert await pending(storage) == []


async def test_session_erased_before_its_first_connection_cannot_start(storage: Storage) -> None:
    session_id = uuid4()
    await storage.session_data.erase(session_id)

    with pytest.raises(SessionErasedError):
        await storage.events.claim_epoch(session_id)


async def test_unavailable_database_is_a_dependency_error(unavailable_storage: Storage) -> None:
    event = journal(uuid4())[0]

    for call in (
        unavailable_storage.events.claim_epoch(event.session_id),
        unavailable_storage.events.require_epoch(event.session_id, 1),
        unavailable_storage.events.append_many(event.session_id, 1, [event]),
        unavailable_storage.events.list_events(event.session_id),
        unavailable_storage.activity.record_reply_failure(event.session_id, 1, NOW),
        unavailable_storage.activity.list_inactive(NOW, 10),
        unavailable_storage.activity.claim_inactive(event.session_id, NOW),
        unavailable_storage.event_outbox.list_pending(10),
        unavailable_storage.event_outbox.mark_published(1),
        unavailable_storage.event_outbox.mark_failed(1, "ConnectionError"),
        unavailable_storage.event_outbox.delete_published(NOW),
    ):
        with pytest.raises(DependencyUnavailableError):
            await call


async def test_erasure_removes_only_the_data_of_one_session(storage: Storage) -> None:
    session_id, other_id = uuid4(), uuid4()
    for owner in (session_id, other_id):
        await write(storage, *journal(owner)[:3])

    assert await storage.session_data.erase(session_id) == {"events": 3}

    assert await storage.events.list_events(session_id) == []
    assert len(await storage.events.list_events(other_id)) == 3
    assert await storage.session_data.erase(session_id) == {"events": 0}


async def test_erasure_of_the_cv_keeps_the_interview(storage: Storage) -> None:
    cv = CandidateCv(specialization="Backend", skills=("Python",))
    context = replace(build_context(kind="personal", cv=cv), session_id=uuid4())
    started, question = journal(context.session_id)[:2]
    assert isinstance(started, SessionStarted)
    await write(storage, replace(started, context=context), question)

    assert await storage.session_data.erase_cv(context.session_id) == 1

    events = await storage.events.list_events(context.session_id)
    assert events == [replace(started, context=replace(context, cv=CandidateCv())), question]
    assert await storage.session_data.erase_cv(uuid4()) == 0


async def start_core_session(storage: Storage, *, with_answer: bool = True) -> tuple[UUID, int]:
    """Store the first question of a session, and an answer to it."""
    context = replace(build_context(kind="personal"), session_id=uuid4())
    started, question, answer = journal(context.session_id)[:3]
    assert isinstance(started, SessionStarted) and isinstance(answer, CandidateMessage)
    epoch = await storage.events.claim_epoch(context.session_id)
    events = [replace(started, context=context), question, *([answer] if with_answer else [])]
    await storage.events.append_many(context.session_id, epoch, events)
    return context.session_id, epoch


def future() -> datetime:
    return datetime.now(UTC) + timedelta(hours=1)


async def test_only_open_sessions_with_an_answer_are_inactive(storage: Storage) -> None:
    session_id, epoch = await start_core_session(storage)
    await start_core_session(storage, with_answer=False)
    await write(storage, *journal(uuid4())[:3])
    erased_id, _ = await start_core_session(storage)
    await storage.session_data.erase(erased_id)

    assert await storage.activity.list_inactive(future(), 10) == [session_id]
    assert await storage.activity.list_inactive(datetime.now(UTC) - timedelta(hours=1), 10) == []

    end = replace(journal(session_id)[-1], seq=100)
    await storage.events.append_many(session_id, epoch, [end])
    assert await storage.activity.list_inactive(future(), 10) == []
    assert await storage.activity.claim_inactive(session_id, future()) is None


async def test_claim_of_an_inactive_session_refuses_the_old_writer_and_keeps_its_age(storage: Storage) -> None:
    session_id, epoch = await start_core_session(storage)

    assert await storage.activity.claim_inactive(session_id, datetime.now(UTC) - timedelta(hours=1)) is None
    claimed = await storage.activity.claim_inactive(session_id, future())

    assert claimed == InactiveSession(session_id, epoch + 1, is_waiting_for_reply=False)
    with pytest.raises(SessionReplacedError):
        await storage.events.append_many(session_id, epoch, [])
    # A process that stops now leaves the session for the next one.
    assert await storage.activity.list_inactive(future(), 10) == [session_id]


async def test_only_the_last_of_parallel_claims_can_close_the_session(storage: Storage) -> None:
    session_id, _ = await start_core_session(storage)
    claims = await asyncio.gather(*(storage.activity.claim_inactive(session_id, future()) for _ in range(3)))
    end = replace(journal(session_id)[-1], seq=100)

    results = await asyncio.gather(
        *(storage.events.append_many(session_id, claim.epoch, [end]) for claim in claims if claim),
        return_exceptions=True,
    )

    assert results.count(None) == 1
    assert sum(isinstance(result, SessionReplacedError) for result in results) == 2


async def test_failed_replies_are_counted_until_the_next_message(storage: Storage) -> None:
    session_id, epoch = await start_core_session(storage)
    later = NOW + timedelta(minutes=1)

    first = await storage.activity.record_reply_failure(session_id, epoch, NOW)
    second = await storage.activity.record_reply_failure(session_id, epoch, later)
    claimed = await storage.activity.claim_inactive(session_id, future())

    assert (first, second) == (ReplyFailures(1, NOW), ReplyFailures(2, NOW))
    assert claimed is not None and claimed.is_waiting_for_reply
    with pytest.raises(SessionReplacedError):
        await storage.activity.record_reply_failure(session_id, epoch, later)

    message = replace(next(e for e in journal(session_id) if isinstance(e, InterviewerMessage)), seq=50)
    await storage.events.append_many(session_id, claimed.epoch, [message])
    assert await storage.activity.record_reply_failure(session_id, claimed.epoch, later) == ReplyFailures(1, later)


async def test_event_for_core_is_stored_once_and_waits_until_it_is_published(storage: Storage) -> None:
    session_id, epoch = await start_core_session(storage)
    context = replace(build_context(kind="personal"), session_id=session_id)
    started, completed = CoreEventBuilder.started(context, NOW), CoreEventBuilder.completed(
        context, NOW, has_answers=True
    )

    await storage.events.append_many(session_id, epoch, [], started)
    await storage.event_outbox.add([*started, *completed])

    pending = await storage.event_outbox.list_pending(10)
    assert [message.event_type for message in pending] == ["interview.started", "interview.completed"]
    assert pending[0].body["event_id"] == str(started[0].event_id)

    await storage.event_outbox.mark_published(pending[0].id)
    await storage.event_outbox.mark_failed(pending[1].id, "DeliveryError")
    assert await storage.event_outbox.list_pending(10) == []
    assert await storage.event_outbox.delete_published(datetime.now(UTC) - timedelta(hours=1)) == 0
    assert await storage.event_outbox.delete_published(future()) == 1


async def test_refused_write_leaves_no_event_for_core(storage: Storage) -> None:
    session_id, epoch = await start_core_session(storage)
    await storage.events.claim_epoch(session_id)
    context = replace(build_context(kind="personal"), session_id=session_id)

    with pytest.raises(SessionReplacedError):
        await storage.events.append_many(session_id, epoch, [], CoreEventBuilder.started(context, NOW))

    assert await storage.event_outbox.list_pending(10) == []
