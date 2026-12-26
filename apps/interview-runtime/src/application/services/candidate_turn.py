from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from datetime import datetime
from uuid import UUID, uuid4

from src.application.dtos.session_output import SessionOutput
from src.application.mappers.session_output_mapper import SessionOutputMapper
from src.application.services.evidence_recorder import EvidenceRecorder
from src.application.services.interviewer_turn import InterviewerTurn
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.hint_given import HintGiven
from src.domain.events.hint_reused import HintReused
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_completed import SessionCompleted
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.session_errors import NoPendingQuestionError, TurnConflictError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.session.session_lock import ISessionLock
from src.domain.services.answer_text import AnswerText
from src.domain.services.core_event_builder import CoreEventBuilder
from src.domain.services.interview_planner import InterviewPlanner
from src.domain.services.journal_folder import JournalFolder
from src.domain.services.localized_text import LocalizedText
from src.domain.services.session_rules import SessionRules


# An answer and a skipped question are the same turn: both start the interview, count as an answer and get a reply.
class CandidateTurn:
    def __init__(
        self,
        lock: ISessionLock,
        event_repository: IInterviewEventRepository,
        evidence_recorder: EvidenceRecorder,
        interviewer_turn: InterviewerTurn,
        clock: Callable[[], datetime],
    ) -> None:
        self._lock = lock
        self._event_repository = event_repository
        self._evidence_recorder = evidence_recorder
        self._interviewer_turn = interviewer_turn
        self._clock = clock

    async def run(
        self, connection: InterviewConnection, turn_id: UUID, text: str | None
    ) -> AsyncGenerator[SessionOutput, None]:
        session_id = connection.session_id
        async with self._lock.hold(session_id):
            events = await self._event_repository.command_events(session_id, connection.epoch)
            if not events:
                raise NoPendingQuestionError()
            connection = SessionRules.pinned(connection, events)
            state = JournalFolder.fold(events)
            is_skipped = text is None
            text = LocalizedText.skip(connection.language) if text is None else AnswerText.normalize(text)

            existing = self._find_turn(events, turn_id)
            if existing is not None:
                if isinstance(existing, HintGiven | HintReused) or (existing.is_skipped, existing.text) != (
                    is_skipped,
                    text,
                ):
                    raise TurnConflictError()
                replies = self._replies_to(events, existing)
                if replies:
                    for reply in replies:
                        yield reply
                    return
            SessionRules.require_open(state)
            if existing is None:
                now = self._clock()
                SessionRules.require_in_time(connection.context, has_answers=state.has_answers, now=now)
                if InterviewPlanner(connection.context.template).pending_question(state) is None:
                    raise NoPendingQuestionError()
                existing = CandidateMessage(
                    event_id=uuid4(),
                    session_id=session_id,
                    seq=state.last_seq + 1,
                    occurred_at=now,
                    turn_id=turn_id,
                    text=text,
                    is_skipped=is_skipped,
                )
                # The first answer starts the interview for Core, so both are stored or none.
                messages = [] if state.has_answers else CoreEventBuilder.started(connection.context, now)
                await self._event_repository.append_many(session_id, connection.epoch, [existing], messages)
                events.append(existing)

            await self._evidence_recorder.record(connection, events, existing)
            async with aclosing(self._interviewer_turn.run(connection, events, turn_id)) as outputs:
                async for output in outputs:
                    yield output

    @staticmethod
    def _find_turn(events: list[SessionEvent], turn_id: UUID) -> CandidateMessage | HintGiven | HintReused | None:
        return next(
            (e for e in events if isinstance(e, CandidateMessage | HintGiven | HintReused) and e.turn_id == turn_id),
            None,
        )

    @staticmethod
    def _replies_to(events: list[SessionEvent], answer: CandidateMessage) -> list[SessionOutput]:
        replies: list[SessionOutput] = []
        for event in events:
            if event.seq <= answer.seq:
                continue
            if isinstance(event, InterviewerMessage) and event.turn_id == answer.turn_id:
                replies.append(SessionOutputMapper.message_completed(event))
            elif isinstance(event, SessionCompleted) and replies:
                replies.append(SessionOutputMapper.session_finished(event))
        return replies
