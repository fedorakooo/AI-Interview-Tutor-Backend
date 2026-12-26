import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from datetime import datetime
from uuid import UUID, uuid4

from src.application.dtos.session_output import SessionOutput
from src.application.interfaces.interview_command_service import IInterviewCommandService
from src.application.mappers.session_output_mapper import SessionOutputMapper
from src.application.services.candidate_turn import CandidateTurn
from src.application.services.evidence_recorder import EvidenceRecorder
from src.application.services.session_closer import SessionCloser
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.enums.completion_reason import CompletionReason
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.hint_given import HintGiven
from src.domain.events.hint_reused import HintReused
from src.domain.events.session_completed import SessionCompleted
from src.domain.exceptions.session_errors import HintUnavailableError, NoPendingQuestionError, TurnConflictError
from src.domain.interfaces.ai.hint_writer import IHintWriter
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.session.session_lock import ISessionLock
from src.domain.services.answer_leak_detector import AnswerLeakDetector
from src.domain.services.interview_planner import ASKING_KINDS, InterviewPlanner
from src.domain.services.journal_folder import JournalFolder
from src.domain.services.localized_text import LocalizedText
from src.domain.services.session_rules import SessionRules
from src.domain.value_objects.hint_request import HintRequest
from src.domain.value_objects.message_record import MessageRecord
from src.domain.value_objects.model_operation import ModelOperation

logger = logging.getLogger(__name__)

MAX_HINT_LENGTH = 1000


class InterviewCommandService(IInterviewCommandService):
    def __init__(
        self,
        lock: ISessionLock,
        event_repository: IInterviewEventRepository,
        candidate_turn: CandidateTurn,
        evidence_recorder: EvidenceRecorder,
        session_closer: SessionCloser,
        hint_writer: IHintWriter,
        clock: Callable[[], datetime],
    ) -> None:
        self._lock = lock
        self._event_repository = event_repository
        self._candidate_turn = candidate_turn
        self._evidence_recorder = evidence_recorder
        self._session_closer = session_closer
        self._hint_writer = hint_writer
        self._clock = clock

    async def request_hint(self, connection: InterviewConnection, turn_id: UUID) -> AsyncGenerator[SessionOutput, None]:
        session_id = connection.session_id
        async with self._lock.hold(session_id):
            events = await self._event_repository.command_events(session_id, connection.epoch)
            if not events:
                raise NoPendingQuestionError()
            if any(isinstance(event, CandidateMessage) and event.turn_id == turn_id for event in events):
                raise TurnConflictError()
            hints = [event for event in events if isinstance(event, HintGiven)]
            reused = next((e for e in events if isinstance(e, HintReused) and e.turn_id == turn_id), None)
            hint = next(
                (item for item in hints if item.turn_id == turn_id or (reused and item.event_id == reused.hint_id)),
                None,
            )
            if hint is not None:
                yield SessionOutputMapper.hint(hint)
                return

            connection = SessionRules.pinned(connection, events)
            state = JournalFolder.fold(events)
            SessionRules.require_open(state)
            SessionRules.require_in_time(connection.context, has_answers=state.has_answers, now=self._clock())
            question = InterviewPlanner(connection.context.template).pending_question(state)
            if question is None:
                raise NoPendingQuestionError()
            if question.kind not in ASKING_KINDS:
                raise HintUnavailableError()
            # One question has one hint, because a hint before the first answer is not charged.
            hint = next((item for item in hints if item.question_seq == question.seq), None)
            if hint is None:
                text = await self._write_hint(connection, question, turn_id)
                hint = HintGiven(
                    event_id=uuid4(),
                    session_id=session_id,
                    seq=state.last_seq + 1,
                    occurred_at=self._clock(),
                    turn_id=turn_id,
                    question_seq=question.seq,
                    text=text,
                )
                await self._event_repository.append_many(session_id, connection.epoch, [hint])
            else:
                alias = HintReused(
                    event_id=uuid4(),
                    session_id=session_id,
                    seq=state.last_seq + 1,
                    occurred_at=self._clock(),
                    turn_id=turn_id,
                    hint_id=hint.event_id,
                )
                await self._event_repository.append_many(session_id, connection.epoch, [alias])
            yield SessionOutputMapper.hint(hint)

    async def skip_question(
        self, connection: InterviewConnection, turn_id: UUID
    ) -> AsyncGenerator[SessionOutput, None]:
        async with aclosing(self._candidate_turn.run(connection, turn_id, None)) as outputs:
            async for output in outputs:
                yield output

    async def end_session(self, connection: InterviewConnection) -> AsyncGenerator[SessionOutput, None]:
        session_id = connection.session_id
        async with self._lock.hold(session_id):
            events = await self._event_repository.command_events(session_id, connection.epoch)
            if not events:
                raise NoPendingQuestionError()
            connection = SessionRules.pinned(connection, events)
            state = JournalFolder.fold(events)
            last = events[-1]
            if isinstance(last, SessionCompleted):
                yield SessionOutputMapper.session_finished(last)
                return
            SessionRules.require_open(state)
            # The reply to the last answer may have failed. The answer still counts in the result.
            if state.messages and state.messages[max(state.messages)].role == "candidate":
                answer = next(event for event in reversed(events) if isinstance(event, CandidateMessage))
                await self._evidence_recorder.record(connection, events, answer)
            closing = self._session_closer.complete(connection, events, CompletionReason.CANDIDATE_ENDED)
            async with aclosing(closing) as outputs:
                async for output in outputs:
                    yield output

    async def _write_hint(self, connection: InterviewConnection, question: MessageRecord, turn_id: UUID) -> str:
        template = connection.context.template
        focus = template.focus_by_id(question.focus_id or "")
        operation = ModelOperation(connection.session_id, connection.context.workspace_id, turn_id)
        text = await self._hint_writer.write(
            HintRequest(
                language=template.language,
                skill=focus.skill,
                expected_level=focus.expected_level,
                question_text=question.text,
                operation_id=operation.id,
            )
        )
        # The model does not get the reference answers, but it can come to the same words itself.
        references = [item.reference_answer for item in template.custom_questions if item.focus_id == focus.id]
        if text and not AnswerLeakDetector.has_leak(text, references):
            return text[:MAX_HINT_LENGTH]
        logger.warning("The hint of session %s was empty or repeated a reference answer", connection.session_id)
        return LocalizedText.fallback_hint(template.language)
