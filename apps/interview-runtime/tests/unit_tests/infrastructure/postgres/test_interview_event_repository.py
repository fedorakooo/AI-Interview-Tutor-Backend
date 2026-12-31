from dataclasses import replace

import pytest
from sqlalchemy.dialects.postgresql.asyncpg import dialect
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_started import SessionStarted
from src.infrastructure.mappers.session_event_row_mapper import SessionEventRowMapper
from src.infrastructure.postgres.json_document import replace_zero_characters
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository

from tests.fakes.builders import build_context, build_events
from tests.fakes.harness import TEST_CV

EVENTS = build_events()
COLUMN_NAMES = {"session_id", "seq", "event_id", "type", "occurred_at"}


@pytest.mark.parametrize("event", EVENTS, ids=lambda event: f"{event.seq}-{type(event).__name__}")
def test_row_holds_the_whole_event(event: SessionEvent) -> None:
    row = SessionEventRowMapper.to_row(event)

    assert SessionEventRowMapper.to_domain(row) == event
    assert not COLUMN_NAMES & set(row["payload"])


@pytest.mark.parametrize("kind", ["personal", "corporate"])
def test_start_event_stores_only_the_professional_data_of_the_cv(kind: str) -> None:
    context = build_context(CvPolicy.REQUIRED, kind, TEST_CV)
    started = EVENTS[0]
    assert isinstance(started, SessionStarted)

    stored = SessionEventRowMapper.to_row(replace(started, session_id=context.session_id, context=context))

    assert set(stored["payload"]["context"]["cv"]) == {"specialization", "skills", "experience"}


def test_payload_has_the_fields_that_the_load_test_reads() -> None:
    rows = {row["event_type"]: row["payload"] for row in map(SessionEventRowMapper.to_row, EVENTS)}

    assert {"text", "turn_id"} <= set(rows["candidate_message"])
    assert {"text", "turn_id"} <= set(rows["interviewer_message"])
    assert isinstance(rows["evidence_recorded"]["evidence"]["answer_seq"], int)


def test_event_is_inserted_into_the_schema_of_the_runtime() -> None:
    statement = str(InterviewEventRepository.insert_events(EVENTS[:2]).compile(dialect=dialect()))

    assert statement.startswith("INSERT INTO interview.session_events (")


def test_zero_character_is_replaced_at_every_depth() -> None:
    document = {"text": "a\x00b", "items": [{"text": "\x00"}], "number": 1, "nothing": None}

    assert replace_zero_characters(document) == {
        "text": "a\ufffdb",
        "items": [{"text": "\ufffd"}],
        "number": 1,
        "nothing": None,
    }


def test_journal_written_before_the_hints_and_skips_is_still_read() -> None:
    for event in EVENTS:
        row = SessionEventRowMapper.to_row(event)
        row["payload"].pop("skipped", None)
        row["payload"].get("evidence", {}).pop("assisted", None)

        assert SessionEventRowMapper.to_domain(row) == event


def test_journal_of_a_session_that_started_before_the_removal_of_hiring_is_still_read() -> None:
    context = build_context(CvPolicy.REQUIRED, cv=TEST_CV)
    started = EVENTS[0]
    assert isinstance(started, SessionStarted)
    event = replace(started, session_id=context.session_id, context=context)
    row = SessionEventRowMapper.to_row(event)
    row["payload"]["attempt_id"] = str(context.session_id)
    row["payload"]["context"]["source_reference"] = None
    row["payload"]["context"]["template"] |= {
        "attempt_limit": 1,
        "brief": "",
        "red_flags": [],
        "candidate_feedback": False,
    }

    assert SessionEventRowMapper.to_domain(row) == event
