import logging
from collections.abc import Callable
from datetime import datetime
from uuid import uuid4

from src.domain.entities.interview_connection import InterviewConnection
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
        question = next(
            (state.messages[seq] for seq in sorted(state.messages, reverse=True) if seq < answer.seq),
            None,
        )
        if question is None or question.role != "interviewer" or question.kind not in ASKING_KINDS:
            return

        template = connection.context.template
        focus = template.focus_by_id(question.focus_id or "")
        # The coverage of the topic is stored together with the evidence, so an answer that has it is complete.
        if any(
            isinstance(event, FocusCoverageChanged) and event.seq > answer.seq and event.focus_id == focus.id
            for event in events
        ):
            return

        if answer.is_skipped:
            result = self._skipped(focus, answer)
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
        new_events: list[SessionEvent] = []
        for item in items:
            new_events.append(
                EvidenceRecorded(
                    event_id=uuid4(),
                    session_id=answer.session_id,
                    seq=events[-1].seq + len(new_events) + 1,
                    occurred_at=self._clock(),
                    evidence=item,
                )
            )

        planner = InterviewPlanner(template)
        state = JournalFolder.fold([*events, *new_events])
        # The planner keeps only the subtopics of the given topic. An equal name in two topics counts for the asked one.
        others = tuple(topic for topic in result.covered_must_cover if topic not in focus.must_cover)
        touched = [item.focus_id for item in items]
        touched += [area.id for area in template.criteria if not set(others).isdisjoint(area.must_cover)]
        for focus_id in dict.fromkeys([focus.id, *touched]):
            status, count, covered = planner.coverage_after_answer(
                state, focus_id, result.covered_must_cover if focus_id == focus.id else others
            )
            new_events.append(
                FocusCoverageChanged(
                    event_id=uuid4(),
                    session_id=answer.session_id,
                    seq=events[-1].seq + len(new_events) + 1,
                    occurred_at=self._clock(),
                    focus_id=focus_id,
                    status=status,
                    evidence_count=count,
                    covered_must_cover=covered,
                )
            )
        await self._event_repository.append_many(connection.session_id, connection.epoch, new_events)
        events.extend(new_events)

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
    def _skipped(focus: FocusArea, answer: CandidateMessage) -> EvaluationResult:
        draft = EvidenceDraft(
            focus_id=focus.id, level=EvidenceLevel.WEAK, quotes=(answer.text,), reasoning=SKIPPED_REASONING
        )
        return EvaluationResult(answer_was_complete=True, evidence=(draft,))
