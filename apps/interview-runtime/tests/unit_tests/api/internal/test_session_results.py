from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from contracts.assessment import SessionResultView
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.api.exception_handler import register_exception_handlers
from src.api.internal.router import router as internal_router
from src.config import settings
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.evidence_recorded import EvidenceRecorded
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.events.session_started import SessionStarted

from tests.fakes.builders import build_context, build_events
from tests.fakes.stack import FakeStack

TOKEN = "internal-secret"


@pytest.fixture(autouse=True)
def internal_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "internal_service_token", TOKEN)


def core_journal() -> tuple[UUID, list[SessionEvent]]:
    """The journal of a whole interview."""
    context = build_context(CvPolicy.REQUIRED)
    events = [replace(event, session_id=context.session_id) for event in build_events()]
    first = events[0]
    assert isinstance(first, SessionStarted)
    events[0] = replace(first, context=context)
    return context.session_id, events


def api(session_id: UUID, events: list[SessionEvent]) -> TestClient:
    stack = FakeStack()
    stack.event_repository.events[session_id] = events
    app = FastAPI()
    app.include_router(internal_router)
    register_exception_handlers(app)
    app.state.container = stack.container
    return TestClient(app, headers={"X-Internal-Service-Token": TOKEN})


def ended_by(event_type: type, events: list[SessionEvent], **fields: object) -> list[SessionEvent]:
    last = events[-1]
    return events[:-1] + [
        event_type(
            event_id=last.event_id, session_id=last.session_id, seq=last.seq, occurred_at=last.occurred_at, **fields
        )
    ]


def test_the_result_holds_the_transcript_the_evidence_and_the_coverage() -> None:
    session_id, events = core_journal()

    response = api(session_id, events).get(f"/api/internal/session-results/{session_id}")

    assert response.status_code == 200, response.text
    result = SessionResultView.model_validate_json(response.content)
    texts = {message.seq: message.text for message in result.messages}
    assert len(result.evidence) == 9
    for item in result.evidence:
        for quote in item.quotes:
            assert texts[quote.event_seq][quote.start : quote.end] == quote.text
    assert {item.focus_id: item.covered_must_cover for item in result.coverage}["databases"] == [
        "indexes",
        "transactions",
    ]


def test_hints_and_skipped_questions_are_marked() -> None:
    session_id, events = core_journal()
    first_answer = next(index for index, event in enumerate(events) if isinstance(event, CandidateMessage))
    answer = events[first_answer]
    assert isinstance(answer, CandidateMessage)
    events[first_answer] = replace(answer, is_skipped=True)
    recorded = next(index for index, event in enumerate(events) if isinstance(event, EvidenceRecorded))
    evidence = events[recorded]
    assert isinstance(evidence, EvidenceRecorded)
    events[recorded] = replace(evidence, evidence=replace(evidence.evidence, is_assisted=True))

    response = api(session_id, events).get(f"/api/internal/session-results/{session_id}")

    result = SessionResultView.model_validate_json(response.content)
    assert [message.seq for message in result.messages if message.is_skipped] == [events[first_answer].seq]
    assert [item.is_assisted for item in result.evidence] == [True] + [False] * 8


def test_an_abandoned_session_has_a_result_too() -> None:
    session_id, events = core_journal()

    response = api(session_id, ended_by(SessionAbandoned, events)).get(f"/api/internal/session-results/{session_id}")

    assert response.status_code == 200
    assert len(response.json()["evidence"]) == 9


def test_a_session_that_runs_or_has_failed_has_no_result() -> None:
    session_id, events = core_journal()
    failed = ended_by(SessionFailed, events, error_code="REPLY_FAILED")

    for journal in (events[:-1], failed):
        response = api(session_id, journal).get(f"/api/internal/session-results/{session_id}")
        assert response.status_code == 409, response.text


def test_unknown_and_erased_sessions_are_not_found() -> None:
    session_id, _ = core_journal()
    client = api(session_id, [])

    assert client.get(f"/api/internal/session-results/{session_id}").status_code == 404
    assert client.get(f"/api/internal/session-results/{uuid4()}").status_code == 404


def test_the_result_needs_the_service_token() -> None:
    session_id, events = core_journal()
    client = api(session_id, events)
    client.headers.pop("X-Internal-Service-Token")

    assert client.get(f"/api/internal/session-results/{session_id}").status_code == 401


def test_evidence_from_the_answer_to_another_question_is_marked() -> None:
    session_id, events = core_journal()
    recorded = next(index for index, event in enumerate(events) if isinstance(event, EvidenceRecorded))
    evidence = events[recorded]
    assert isinstance(evidence, EvidenceRecorded)
    other = next(topic for topic in ("testing", "databases") if topic != evidence.evidence.focus_id)
    events[recorded] = replace(evidence, evidence=replace(evidence.evidence, focus_id=other))

    response = api(session_id, events).get(f"/api/internal/session-results/{session_id}")

    result = SessionResultView.model_validate_json(response.content)
    assert [item.is_side for item in result.evidence] == [True] + [False] * 8
