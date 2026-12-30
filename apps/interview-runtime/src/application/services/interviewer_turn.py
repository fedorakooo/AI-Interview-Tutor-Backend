from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_output import SessionOutput
from src.application.mappers.session_output_mapper import SessionOutputMapper
from src.application.services.reply_failure_handler import ReplyFailureHandler
from src.application.services.session_closer import SessionCloser
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.entities.session_state import SessionState
from src.domain.enums.message_kind import MessageKind
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.session_errors import EmptyInterviewerMessageError
from src.domain.interfaces.ai.interviewer_agent import IInterviewerAgent
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.services.answer_leak_detector import AnswerLeakDetector
from src.domain.services.interview_planner import InterviewPlanner
from src.domain.services.journal_folder import JournalFolder
from src.domain.services.localized_text import LocalizedText
from src.domain.value_objects.ask_focus import AskFocus
from src.domain.value_objects.ask_intro import AskIntro
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.complete import Complete
from src.domain.value_objects.interviewer_request import InterviewerRequest
from src.domain.value_objects.model_operation import ModelOperation
from src.domain.value_objects.next_action import NextAction

TRANSCRIPT_TAIL = 8


class InterviewerTurn:
    def __init__(
        self,
        event_repository: IInterviewEventRepository,
        interviewer: IInterviewerAgent,
        session_closer: SessionCloser,
        reply_failure_handler: ReplyFailureHandler,
        clock: Callable[[], datetime],
    ) -> None:
        self._event_repository = event_repository
        self._interviewer = interviewer
        self._session_closer = session_closer
        self._reply_failure_handler = reply_failure_handler
        self._clock = clock

    async def run(
        self, connection: InterviewConnection, events: list[SessionEvent], turn_id: UUID
    ) -> AsyncGenerator[SessionOutput, None]:
        template = connection.context.template
        state = JournalFolder.fold(events)
        action = InterviewPlanner(template).next_action(state, state.active_elapsed(self._clock()))
        cv = connection.context.cv if state.cv_attached else None
        request = self._request(connection, state, action, cv, turn_id)
        references: tuple[str, ...] = ()
        if request.transcript and request.transcript[-1].is_skipped:
            references = tuple(q.reference_answer for q in template.custom_questions if q.reference_answer)

        message_id = uuid4()
        parts: list[str] = []
        try:
            async with aclosing(self._interviewer.stream_message(request)) as deltas:
                async for delta in deltas:
                    parts.append(delta)
                    # A reference phrase may span chunks. Nothing sent to the client can be taken back.
                    if not references:
                        yield MessageDelta(turn_id=turn_id, message_id=message_id, delta=delta)
            text = "".join(parts).strip() or self._fallback_text(request)
            if references:
                if AnswerLeakDetector.has_leak(text, references):
                    text = self._safe_reply(request, references)
                yield MessageDelta(turn_id=turn_id, message_id=message_id, delta=text)
        except Exception:
            await self._reply_failure_handler.register(connection, events)
            raise

        message = InterviewerMessage(
            event_id=message_id,
            session_id=state.session_id,
            seq=events[-1].seq + 1,
            occurred_at=self._clock(),
            turn_id=turn_id,
            kind=self._message_kind(action),
            text=text,
            focus_id=action.focus_id if isinstance(action, AskFocus) else None,
            custom_question_index=action.custom_question_index if isinstance(action, AskFocus) else None,
        )
        if isinstance(action, Complete):
            closing = self._session_closer.complete(connection, events, action.reason, message)
            async with aclosing(closing) as outputs:
                async for output in outputs:
                    yield output
            return
        await self._event_repository.append_many(connection.session_id, connection.epoch, [message])
        events.append(message)
        yield SessionOutputMapper.message_completed(message)

    @staticmethod
    def _safe_reply(request: InterviewerRequest, references: tuple[str, ...]) -> str:
        question = request.custom_question
        if question and not AnswerLeakDetector.has_leak(question.text, references):
            return question.text
        if request.focus:
            skill = request.focus.skill
            if AnswerLeakDetector.has_leak(skill, references):
                return LocalizedText.next_question(request.template.language, None)
            return LocalizedText.next_question(request.template.language, skill)
        return LocalizedText.closing(request.template.language)

    @staticmethod
    def _message_kind(action: NextAction) -> MessageKind:
        if isinstance(action, AskIntro):
            return MessageKind.INTRO
        if isinstance(action, AskFocus):
            return action.kind
        return MessageKind.CLOSING

    @staticmethod
    def _fallback_text(request: InterviewerRequest) -> str:
        if request.custom_question is not None:
            return request.custom_question.text
        raise EmptyInterviewerMessageError()

    @staticmethod
    def _request(
        connection: InterviewConnection,
        state: SessionState,
        action: NextAction,
        cv: CandidateCv | None,
        turn_id: UUID,
    ) -> InterviewerRequest:
        template = connection.context.template
        focus = template.focus_by_id(action.focus_id) if isinstance(action, AskFocus) else None
        # Keep the original template for evaluation only, including after a reconnect.
        questions = tuple(replace(q, reference_answer=None) for q in template.custom_questions)
        template = replace(template, custom_questions=questions)
        custom = None
        if isinstance(action, AskFocus) and action.custom_question_index is not None:
            custom = template.custom_questions[action.custom_question_index]
        tail = tuple(state.messages[seq] for seq in sorted(state.messages))[-TRANSCRIPT_TAIL:]
        return InterviewerRequest(
            template=template,
            action=action,
            focus=focus,
            custom_question=custom,
            coverage=state.coverage.get(focus.id) if focus else None,
            cv=cv,
            transcript=tail,
            operation_id=ModelOperation(connection.session_id, connection.context.workspace_id, turn_id).id,
        )
