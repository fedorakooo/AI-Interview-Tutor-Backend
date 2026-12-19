from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

from src.domain.entities.interview_connection import InterviewConnection
from src.domain.entities.session_state import SessionState
from src.domain.enums.session_status import SessionStatus
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.session_errors import (
    SessionAbandonedError,
    SessionCompletedError,
    SessionExpiredError,
    SessionFailedError,
)
from src.domain.services.journal_folder import JournalFolder
from src.domain.value_objects.interview_context import InterviewContext


class SessionRules:
    @staticmethod
    def pinned(connection: InterviewConnection, events: Sequence[SessionEvent]) -> InterviewConnection:
        stored = JournalFolder.stored_context(events)
        return connection if stored is None else replace(connection, context=stored)

    @staticmethod
    def require_not_broken_off(state: SessionState) -> None:
        if state.status == SessionStatus.FAILED:
            raise SessionFailedError()
        if state.status == SessionStatus.ABANDONED:
            raise SessionAbandonedError()

    @staticmethod
    def require_open(state: SessionState) -> None:
        SessionRules.require_not_broken_off(state)
        if state.status == SessionStatus.COMPLETED:
            raise SessionCompletedError()

    @staticmethod
    def require_in_time(context: InterviewContext, *, has_answers: bool, now: datetime) -> None:
        if not has_answers and context.start_deadline is not None and now > context.start_deadline:
            raise SessionExpiredError()
