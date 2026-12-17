from datetime import UTC, datetime, timedelta
from itertools import permutations
from typing import Any
from uuid import uuid4

import pytest

from platform_core.training.domain.errors import SessionExpiredError, SessionFinishedError
from platform_core.training.domain.session import (
    EXPIRY_GRACE,
    OUTCOMES,
    START_WINDOW,
    InterviewSession,
    SessionOutcome,
    SessionStatus,
)

CREATED_AT = datetime(2026, 12, 17, 10, tzinfo=UTC)
DEADLINE = CREATED_AT + START_WINDOW
EXPIRY = DEADLINE + EXPIRY_GRACE
IN_TIME = CREATED_AT + timedelta(minutes=3)


def new_session(**changes: Any) -> InterviewSession[str]:
    return InterviewSession(
        workspace_id=uuid4(),
        user_id=uuid4(),
        title="Python",
        template_version_id=uuid4(),
        context="private text",
        idempotency_key="key",
        request_hash="hash",
        created_at=CREATED_AT,
        start_deadline=DEADLINE,
        **changes,
    )


def test_session_starts_once() -> None:
    session = new_session()

    assert session.start(IN_TIME, has_other_active=False)
    assert not session.start(IN_TIME + timedelta(minutes=1), has_other_active=False)
    assert (session.status, session.started_at) == (SessionStatus.IN_PROGRESS, IN_TIME)


def test_start_after_the_deadline_changes_nothing() -> None:
    session = new_session()

    assert session.start(DEADLINE, has_other_active=False)
    session = new_session()
    assert not session.start(DEADLINE + timedelta(seconds=1), has_other_active=False)
    assert (session.status, session.started_at) == (SessionStatus.CREATED, None)


def test_session_expires_only_after_the_grace_and_once() -> None:
    session = new_session()

    assert not session.expire(EXPIRY - timedelta(seconds=1))
    assert session.expire(EXPIRY)
    assert not session.expire(EXPIRY)
    assert session.status == SessionStatus.EXPIRED


@pytest.mark.parametrize("status", [item for item in SessionStatus if item != SessionStatus.CREATED])
def test_only_a_session_that_waits_expires(status: SessionStatus) -> None:
    session = new_session(status=status)

    assert not session.expire(EXPIRY)
    assert session.status == status


def test_late_message_about_a_start_in_time_returns_an_expired_session() -> None:
    session = new_session(status=SessionStatus.EXPIRED)

    assert session.start(IN_TIME, has_other_active=False)
    assert session.status == SessionStatus.IN_PROGRESS


def test_late_start_does_not_make_a_second_active_session() -> None:
    session = new_session(status=SessionStatus.EXPIRED)

    assert session.start(IN_TIME, has_other_active=True)
    assert (session.status, session.started_at) == (SessionStatus.EXPIRED, IN_TIME)
    session.check_open()
    assert session.finish(SessionStatus.COMPLETED, EXPIRY)
    assert session.status == SessionStatus.COMPLETED


@pytest.mark.parametrize("outcome", OUTCOMES)
def test_every_order_of_the_messages_gives_the_same_result(outcome: SessionOutcome) -> None:
    finished_at = EXPIRY + timedelta(minutes=20)
    results = set()
    for order in permutations(["start", "finish", "expire", "start", "finish"]):
        session = new_session()
        for step in order:
            if step == "start":
                session.start(IN_TIME, has_other_active=False)
            elif step == "finish":
                session.finish(outcome, finished_at)
            else:
                session.expire(EXPIRY)
        results.add((session.status, session.started_at, session.finished_at))
    assert results == {(outcome, IN_TIME, finished_at)}


def test_first_outcome_stays() -> None:
    session = new_session(status=SessionStatus.IN_PROGRESS, started_at=IN_TIME)

    assert session.finish(SessionStatus.FAILED, EXPIRY)
    assert not session.finish(SessionStatus.COMPLETED, EXPIRY)
    assert session.status == SessionStatus.FAILED


@pytest.mark.parametrize("status", [SessionStatus.CREATED, SessionStatus.IN_PROGRESS])
def test_active_session_takes_a_connection(status: SessionStatus) -> None:
    session = new_session(status=status)

    session.check_open()
    session.check_connection()


def test_expired_session_takes_no_connection() -> None:
    session = new_session(status=SessionStatus.EXPIRED)

    for check in (session.check_open, session.check_connection):
        with pytest.raises(SessionExpiredError):
            check()


@pytest.mark.parametrize("status", OUTCOMES)
def test_finished_session_gives_no_new_token_but_shows_its_end(status: SessionStatus) -> None:
    session = new_session(status=status, started_at=IN_TIME)

    with pytest.raises(SessionFinishedError):
        session.check_open()
    session.check_connection()


def test_context_stays_out_of_the_logs() -> None:
    assert "private text" not in repr(new_session())
