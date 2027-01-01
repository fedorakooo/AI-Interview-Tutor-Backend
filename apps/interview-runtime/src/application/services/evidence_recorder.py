import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from uuid import uuid4

from src.domain.entities.interview_connection import InterviewConnection
from src.domain.entities.session_state import SessionState
from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.evidence_recorded import EvidenceRecorded
from src.domain.events.focus_coverage_changed import FocusCoverageChanged
from src.domain.events.session_event import SessionEvent
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.services.evidence_builder import EvidenceBuilder
from src.domain.services.interview_planner import ASKING_KINDS, InterviewPlanner
from src.domain.services.journal_folder import JournalFolder
from src.domain.value_objects.evaluation_request import EvaluationRequest
from src.domain.value_objects.evaluation_result import EvaluationResult
from src.domain.value_objects.evidence_draft import EvidenceDraft
from src.domain.value_objects.evidence_item import EvidenceItem
from src.domain.value_objects.focus_area import FocusArea
from src.domain.value_objects.interview_template import InterviewTemplate
from src.domain.value_objects.message_record import MessageRecord
from src.domain.value_objects.model_operation import ModelOperation

logger = logging.getLogger(__name__)

SKIPPED_REASONING = "The question was skipped."


class EvidenceRecorder:
    def __init__(
        self,
        event_repository: IInterviewEventRepository,
        evaluator: IAnswerEvaluator,
        clock: Callable[[], datetime],
    ) -> None:
        self._event_repository = event_repository
        self._evaluator = evaluator
        self._clock = clock

    async def record(
        self, connection: InterviewConnection, events: list[SessionEvent], answer: CandidateMessage
    ) -> None:
        state = JournalFolder.fold(events)
        question = self._find_question(state, answer)
        if question is None:
            return

        template = connection.context.template
        focus = template.focus_by_id(question.focus_id or "")
        if self._is_recorded(events, answer, focus):
            return

        if answer.is_skipped:
            result = self._build_skipped_result(focus, answer)
        else:
            result = await self._evaluate(connection, template, focus, question, answer)

        items = EvidenceBuilder.build(
            result.evidence,
            template,
            focus.id,
            answer.session_id,
            question.seq,
            answer.seq,
            answer.text,
            is_assisted=question.seq in state.hinted_questions,
        )
        evidence_events = self._build_evidence_events(items, state)
        state = JournalFolder.fold([*events, *evidence_events])
        planner = InterviewPlanner(template)
        topics_by_focus = planner.group_topics_by_focus(focus, items, result.covered_must_cover)
        new_events = [*evidence_events, *self._build_coverage_events(topics_by_focus, planner, state)]
        await self._event_repository.append_many(connection.session_id, connection.epoch, new_events)
        events.extend(new_events)

    @staticmethod
    def _find_question(state: SessionState, answer: CandidateMessage) -> MessageRecord | None:
        previous_seq = max((seq for seq in state.messages if seq < answer.seq), default=None)
        if previous_seq is None:
            return None
        question = state.messages[previous_seq]
        return question if question.role == "interviewer" and question.kind in ASKING_KINDS else None

    @staticmethod
    def _is_recorded(events: Sequence[SessionEvent], answer: CandidateMessage, focus: FocusArea) -> bool:
        """The coverage of the topic is stored together with the evidence, so an answer that has it is complete."""
        return any(
            isinstance(event, FocusCoverageChanged) and event.seq > answer.seq and event.focus_id == focus.id
            for event in events
        )

    async def _evaluate(
        self,
        connection: InterviewConnection,
        template: InterviewTemplate,
        focus: FocusArea,
        question: MessageRecord,
        answer: CandidateMessage,
    ) -> EvaluationResult:
        operation = ModelOperation(answer.session_id, connection.context.workspace_id, answer.event_id)
        try:
            return await self._evaluator.evaluate(
                EvaluationRequest(
                    template=template,
                    target_focus=focus,
                    question_text=question.text,
                    answer_text=answer.text,
                    operation_id=operation.id,
                )
            )
        except Exception:
            logger.exception("Answer evaluation failed for session %s", answer.session_id)
            return EvaluationResult(answer_was_complete=False)

    @staticmethod
    def _build_skipped_result(focus: FocusArea, answer: CandidateMessage) -> EvaluationResult:
        draft = EvidenceDraft(
            focus_id=focus.id, level=EvidenceLevel.WEAK, quotes=(answer.text,), reasoning=SKIPPED_REASONING
        )
        return EvaluationResult(answer_was_complete=True, evidence=(draft,))

    def _build_evidence_events(self, items: Iterable[EvidenceItem], state: SessionState) -> list[SessionEvent]:
        return [
            EvidenceRecorded(
                event_id=uuid4(),
                session_id=state.session_id,
                seq=seq,
                occurred_at=self._clock(),
                evidence=item,
            )
            for seq, item in enumerate(items, start=state.last_seq + 1)
        ]

    def _build_coverage_events(
        self, topics_by_focus: Mapping[str, tuple[str, ...]], planner: InterviewPlanner, state: SessionState
    ) -> list[SessionEvent]:
        """``state`` already has the evidence of the answer."""
        events: list[SessionEvent] = []
        for seq, (focus_id, topics) in enumerate(topics_by_focus.items(), start=state.last_seq + 1):
            status, count, covered = planner.compute_coverage(state, focus_id, topics)
            events.append(
                FocusCoverageChanged(
                    event_id=uuid4(),
                    session_id=state.session_id,
                    seq=seq,
                    occurred_at=self._clock(),
                    focus_id=focus_id,
                    status=status,
                    evidence_count=count,
                    covered_must_cover=covered,
                )
            )
        return events
