from collections.abc import Sequence
from datetime import datetime

from src.domain.entities.session_state import SessionState
from src.domain.enums.message_kind import MessageKind
from src.domain.enums.session_status import SessionStatus
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.evidence_recorded import EvidenceRecorded
from src.domain.events.focus_coverage_changed import FocusCoverageChanged
from src.domain.events.hint_given import HintGiven
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_completed import SessionCompleted
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.events.session_paused import SessionPaused
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.session_errors import InconsistentJournalError
from src.domain.services.evidence_verifier import EvidenceVerifier
from src.domain.value_objects.focus_coverage import FocusCoverage
from src.domain.value_objects.interview_context import InterviewContext
from src.domain.value_objects.message_record import MessageRecord

TERMINAL_STATUSES = (SessionStatus.COMPLETED, SessionStatus.FAILED, SessionStatus.ABANDONED)


class JournalFolder:
    @staticmethod
    def fold(events: Sequence[SessionEvent]) -> SessionState:
        if not events:
            raise InconsistentJournalError("Event log is empty")
        first = events[0]
        if not isinstance(first, SessionStarted):
            raise InconsistentJournalError("Event log must start with SessionStarted")

        state = SessionState(
            session_id=first.session_id,
            template_version=first.template_version,
            cv_attached=first.cv_attached,
            started_at=first.occurred_at,
            last_seq=first.seq,
            last_event_id=first.event_id,
        )
        for event in events[1:]:
            JournalFolder._check_order(state, event)
            # Any event after a pause means that the interview goes on.
            if state.status == SessionStatus.PAUSED:
                JournalFolder._resume(state, event.occurred_at)
            JournalFolder._apply(state, event)
        return state

    @staticmethod
    def stored_context(events: Sequence[SessionEvent]) -> InterviewContext | None:
        first = events[0] if events else None
        return first.context if isinstance(first, SessionStarted) else None

    @staticmethod
    def _check_order(state: SessionState, event: SessionEvent) -> None:
        if state.status in TERMINAL_STATUSES:
            raise InconsistentJournalError("No events are allowed after a terminal event")
        if event.session_id != state.session_id:
            raise InconsistentJournalError("Event belongs to a different session")
        if event.seq <= state.last_seq:
            raise InconsistentJournalError(f"seq must increase monotonically, got {event.seq} after {state.last_seq}")
        if isinstance(event, SessionStarted):
            raise InconsistentJournalError("SessionStarted may appear only once")

    @staticmethod
    def _resume(state: SessionState, at: datetime) -> None:
        state.status = SessionStatus.IN_PROGRESS
        if state.paused_at is not None:
            state.paused_seconds += (at - state.paused_at).total_seconds()
            state.paused_at = None

    @staticmethod
    def _apply(state: SessionState, event: SessionEvent) -> None:
        state.last_seq = event.seq
        state.last_event_id = event.event_id

        if isinstance(event, InterviewerMessage):
            state.messages[event.seq] = MessageRecord(
                seq=event.seq,
                role="interviewer",
                text=event.text,
                kind=event.kind,
                focus_id=event.focus_id,
                custom_question_index=event.custom_question_index,
            )
            if event.kind in (MessageKind.QUESTION, MessageKind.FOLLOW_UP):
                state.questions_asked += 1
        elif isinstance(event, CandidateMessage):
            state.messages[event.seq] = MessageRecord(
                seq=event.seq, role="candidate", text=event.text, is_skipped=event.is_skipped
            )
        elif isinstance(event, HintGiven):
            question = state.messages.get(event.question_seq)
            if question is None or question.role != "interviewer":
                raise InconsistentJournalError(f"Hint question_seq {event.question_seq} is not an interviewer message")
            state.hinted_questions.add(event.question_seq)
        elif isinstance(event, EvidenceRecorded):
            EvidenceVerifier.verify_evidence(event.evidence, state.messages)
            state.evidence.append(event.evidence)
        elif isinstance(event, FocusCoverageChanged):
            state.coverage[event.focus_id] = FocusCoverage(
                focus_id=event.focus_id,
                status=event.status,
                evidence_count=event.evidence_count,
                covered_must_cover=tuple(event.covered_must_cover),
            )
        elif isinstance(event, SessionPaused):
            state.status = SessionStatus.PAUSED
            state.paused_at = event.occurred_at
        elif isinstance(event, SessionCompleted):
            state.status = SessionStatus.COMPLETED
            state.completion_reason = event.reason
        elif isinstance(event, SessionFailed):
            state.status = SessionStatus.FAILED
            state.failure_code = event.error_code
        elif isinstance(event, SessionAbandoned):
            state.status = SessionStatus.ABANDONED
