import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from src.app.storage import Storage
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError

from tests.fakes.builders import build_context
from tests.fakes.harness import TEST_CV
from tests.integration_tests.samples import completion, feedback, journal, report, review

# Every test here runs for the fake of the unit tests, MongoDB and PostgreSQL.
PARALLEL_WRITES = 10


async def test_events_of_every_type_come_back_unchanged_in_the_order_of_seq(storage: Storage) -> None:
    events = journal(uuid4())
    for event in reversed(events):
        await storage.events.append(event)

    stored = await storage.events.list_events(events[0].session_id)

    assert stored == events
    assert all(event.occurred_at.utcoffset() == timedelta(0) for event in stored)


@pytest.mark.parametrize("kind", ["personal", "corporate", "legacy"])
async def test_start_event_keeps_the_context(storage: Storage, kind: str) -> None:
    context = replace(build_context(CvPolicy.REQUIRED, kind, TEST_CV), cv=TEST_CV, cv_reference=None)
    started = journal(context.session_id)[0]
    assert isinstance(started, SessionStarted)
    event = replace(started, context=context)

    await storage.events.append(event)

    assert await storage.events.list_events(context.session_id) == [event]


async def test_session_without_events_is_empty(storage: Storage) -> None:
    await storage.events.append(journal(uuid4())[0])

    assert await storage.events.list_events(uuid4()) == []


async def test_taken_seq_is_a_conflict_and_keeps_the_first_event(storage: Storage) -> None:
    first, second = journal(uuid4())[:2]
    await storage.events.append(first)

    with pytest.raises(EventSeqConflictError):
        await storage.events.append(replace(second, seq=first.seq))

    assert await storage.events.list_events(first.session_id) == [first]


async def test_repeated_event_id_is_a_conflict_in_every_session(storage: Storage) -> None:
    first, second = journal(uuid4())[:2]
    await storage.events.append(first)
    other_session_id = uuid4()

    for repeated in (
        first,
        replace(second, event_id=first.event_id),
        replace(first, session_id=other_session_id),
    ):
        with pytest.raises(EventSeqConflictError):
            await storage.events.append(repeated)

    assert await storage.events.list_events(first.session_id) == [first]
    assert await storage.events.list_events(other_session_id) == []


@pytest.mark.parametrize("position", [0, 1], ids=["first event", "next event"])
async def test_only_one_of_parallel_writes_of_a_seq_succeeds(storage: Storage, position: int) -> None:
    events = journal(uuid4())
    for event in events[:position]:
        await storage.events.append(event)
    rivals = [replace(events[position], event_id=uuid4()) for _ in range(PARALLEL_WRITES)]

    results = await asyncio.gather(*(storage.events.append(rival) for rival in rivals), return_exceptions=True)

    assert results.count(None) == 1
    assert sum(isinstance(result, EventSeqConflictError) for result in results) == PARALLEL_WRITES - 1
    winner = rivals[results.index(None)]
    assert await storage.events.list_events(winner.session_id) == [*events[:position], winner]


async def test_unavailable_database_is_a_dependency_error(unavailable_storage: Storage) -> None:
    event, message = journal(uuid4())[0], completion()

    for call in (
        unavailable_storage.events.append(event),
        unavailable_storage.events.list_events(event.session_id),
        unavailable_storage.completion_outbox.enqueue(message),
        unavailable_storage.completion_outbox.list_pending(10),
        unavailable_storage.completion_outbox.mark_published(message.event_id),
    ):
        with pytest.raises(DependencyUnavailableError):
            await call


async def test_first_report_of_a_session_is_kept_without_its_reviews(storage: Storage) -> None:
    assessment = report(uuid4())
    reviewed = replace(
        assessment, focus=(replace(assessment.focus[0], review=(review("Checked"),)), *assessment.focus[1:])
    )

    await storage.assessments.save(reviewed)
    await storage.assessments.save(replace(assessment, overall_summary="A later duplicate"))

    assert await storage.assessments.get(assessment.session_id) == assessment
    assert await storage.assessments.get(uuid4()) is None


async def test_parallel_reports_of_a_session_leave_one(storage: Storage) -> None:
    session_id = uuid4()
    rivals = [replace(report(session_id), overall_summary=f"Report {number}") for number in range(PARALLEL_WRITES)]

    await asyncio.gather(*(storage.assessments.save(rival) for rival in rivals))

    assert await storage.assessments.get(session_id) in rivals


async def test_reviews_are_grouped_by_focus_in_the_order_of_creation(storage: Storage) -> None:
    session_id = uuid4()
    first, second, third = review("first", 0), review("second", 1), review("third", 2)
    for focus_id, entry in (("databases", third), ("databases", first), ("testing", second)):
        await storage.assessments.add_review(session_id, focus_id, entry)
    await storage.assessments.add_review(uuid4(), "databases", review("other session"))

    reviews = await storage.assessments.list_reviews(session_id)

    assert reviews == {"databases": [first, third], "testing": [second]}
    assert await storage.assessments.list_reviews(uuid4()) == {}


async def test_feedback_version_is_stored_once_and_the_newest_is_returned(storage: Storage) -> None:
    session_id = uuid4()
    versions = [feedback(session_id, number) for number in (1, 2, 10)]

    for version in versions:
        assert await storage.feedback.append(version) is True
    assert await storage.feedback.append(replace(versions[0], text="Changed")) is False
    assert await storage.feedback.append(feedback(uuid4(), 11)) is True

    assert await storage.feedback.latest(session_id) == versions[-1]
    assert await storage.feedback.latest(uuid4()) is None


async def test_only_one_of_parallel_feedback_versions_is_stored(storage: Storage) -> None:
    session_id = uuid4()

    results = await asyncio.gather(*(storage.feedback.append(feedback(session_id, 1)) for _ in range(PARALLEL_WRITES)))

    assert results.count(True) == 1


async def test_completion_is_stored_once_and_waits_until_it_is_published(storage: Storage) -> None:
    outbox = storage.completion_outbox
    messages = [completion(minute) for minute in range(3)]
    for message in (*messages, messages[0]):
        await outbox.enqueue(message)

    assert await outbox.list_pending(10) == messages
    assert await outbox.list_pending(2) == messages[:2]

    await outbox.mark_published(messages[0].event_id)
    await outbox.mark_published(uuid4())
    await outbox.enqueue(messages[0])
    assert await outbox.list_pending(10) == messages[1:]


async def test_erasure_removes_only_the_data_of_one_session(storage: Storage) -> None:
    session_id, other_id = uuid4(), uuid4()
    for owner in (session_id, other_id):
        for event in journal(owner)[:3]:
            await storage.events.append(event)
        await storage.assessments.save(report(owner))
        await storage.assessments.add_review(owner, "databases", review("Checked"))
        for version in (1, 2):
            await storage.feedback.append(feedback(owner, version))

    assert await storage.session_data.erase(session_id) == {"events": 3, "assessments": 1, "reviews": 1, "feedback": 2}

    assert await storage.events.list_events(session_id) == []
    assert await storage.assessments.get(session_id) is None
    assert await storage.assessments.list_reviews(session_id) == {}
    assert await storage.feedback.latest(session_id) is None
    assert len(await storage.events.list_events(other_id)) == 3
    assert await storage.assessments.get(other_id) is not None
    assert set((await storage.session_data.erase(session_id)).values()) == {0}
