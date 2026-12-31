from datetime import timedelta

from src.domain.entities.session_state import SessionState
from src.domain.enums.completion_reason import CompletionReason
from src.domain.enums.coverage_status import CoverageStatus
from src.domain.enums.message_kind import MessageKind
from src.domain.value_objects.ask_focus import AskFocus
from src.domain.value_objects.ask_intro import AskIntro
from src.domain.value_objects.complete import Complete
from src.domain.value_objects.evidence_item import EvidenceItem
from src.domain.value_objects.focus_area import FocusArea
from src.domain.value_objects.focus_coverage import FocusCoverage
from src.domain.value_objects.interview_template import InterviewTemplate
from src.domain.value_objects.message_record import MessageRecord
from src.domain.value_objects.next_action import NextAction

ASKING_KINDS = (MessageKind.QUESTION, MessageKind.FOLLOW_UP)


class InterviewPlanner:
    def __init__(self, template: InterviewTemplate) -> None:
        self._template = template

    def next_action(self, state: SessionState, elapsed: timedelta) -> NextAction:
        if not state.cv_attached and not self._is_intro_asked(state):
            return AskIntro()
        if state.questions_asked >= self._template.question_count:
            return Complete(CompletionReason.QUESTION_BUDGET)
        if elapsed >= timedelta(minutes=self._template.duration_minutes):
            return Complete(CompletionReason.TIME_BUDGET)

        candidates = [
            (self._compute_priority(focus, index, state), focus, custom_index)
            for index, focus in enumerate(self._template.criteria)
            if (custom_index := self._find_pending_custom_question(focus, state)) is not None
            or self._is_open(focus, state)
        ]
        if not candidates:
            return Complete(CompletionReason.ALL_COVERED)

        _, focus, custom_index = min(candidates, key=lambda candidate: candidate[0])
        asked = self.count_questions_asked(focus.id, state)
        kind = MessageKind.QUESTION if asked == 0 else MessageKind.FOLLOW_UP
        return AskFocus(focus_id=focus.id, kind=kind, custom_question_index=custom_index)

    def group_topics_by_focus(
        self, asked_focus: FocusArea, evidence: list[EvidenceItem], covered_topics: tuple[str, ...]
    ) -> dict[str, tuple[str, ...]]:
        # A shared subtopic counts only for the focus that was asked about.
        side_topics = tuple(topic for topic in covered_topics if topic not in asked_focus.must_cover)
        side_topic_names = set(side_topics)
        topics = {asked_focus.id: covered_topics}
        for item in evidence:
            topics.setdefault(item.focus_id, side_topics)
        for area in self._template.criteria:
            if not side_topic_names.isdisjoint(area.must_cover):
                topics.setdefault(area.id, side_topics)
        return topics

    def compute_coverage(
        self, state: SessionState, focus_id: str, covered_topics: tuple[str, ...]
    ) -> tuple[CoverageStatus, int, tuple[str, ...]]:
        focus = self._template.focus_by_id(focus_id)
        previous = state.coverage.get(focus_id)
        covered = list(previous.covered_must_cover) if previous else []
        for topic in covered_topics:
            if topic in focus.must_cover and topic not in covered:
                covered.append(topic)
        evidence_count = sum(item.focus_id == focus_id for item in state.evidence)
        if evidence_count >= focus.min_evidence:
            status = CoverageStatus.COVERED
        elif self.count_questions_asked(focus_id, state) >= focus.max_questions:
            status = CoverageStatus.EXHAUSTED
        else:
            status = CoverageStatus.IN_PROGRESS
        return status, evidence_count, tuple(covered)

    def pending_question(self, state: SessionState) -> MessageRecord | None:
        if not state.messages:
            return None
        last = state.messages[max(state.messages)]
        if last.role == "interviewer" and last.kind != MessageKind.CLOSING:
            return last
        return None

    @staticmethod
    def count_questions_asked(focus_id: str, state: SessionState) -> int:
        return sum(
            1
            for message in state.messages.values()
            if message.role == "interviewer" and message.kind in ASKING_KINDS and message.focus_id == focus_id
        )

    @staticmethod
    def _is_intro_asked(state: SessionState) -> bool:
        return any(message.kind == MessageKind.INTRO for message in state.messages.values())

    def _is_open(self, focus: FocusArea, state: SessionState) -> bool:
        if self._needs_own_question(focus, state):
            return True
        coverage = state.coverage.get(focus.id)
        if coverage is not None and coverage.status in (CoverageStatus.COVERED, CoverageStatus.EXHAUSTED):
            return False
        return self.count_questions_asked(focus.id, state) < focus.max_questions

    def _needs_own_question(self, focus: FocusArea, state: SessionState) -> bool:
        """Answers about other topics can give evidence for a required topic, but they do not replace its question."""
        return focus.required and self.count_questions_asked(focus.id, state) == 0

    def _find_pending_custom_question(self, focus: FocusArea, state: SessionState) -> int | None:
        if self.count_questions_asked(focus.id, state) >= focus.max_questions:
            return None
        asked = {
            message.custom_question_index
            for message in state.messages.values()
            if message.custom_question_index is not None
        }
        for index, question in enumerate(self._template.custom_questions):
            if (
                question.focus_id == focus.id
                and index not in asked
                and (question.required or self._is_open(focus, state))
            ):
                return index
        return None

    def _is_last_chance(self, focus: FocusArea, state: SessionState) -> bool:
        """The questions that are left are only enough for the required topics without an own question."""
        waiting = [area for area in self._template.criteria if self._needs_own_question(area, state)]
        return focus in waiting and self._template.question_count - state.questions_asked <= len(waiting)

    def _compute_priority(
        self, focus: FocusArea, index: int, state: SessionState
    ) -> tuple[int, int, int, int, int, int]:
        coverage = state.coverage.get(focus.id, FocusCoverage(focus_id=focus.id))
        required_custom = any(
            question.focus_id == focus.id and question.required for question in self._template.custom_questions
        )
        deficit = focus.min_evidence - coverage.evidence_count
        if self._needs_own_question(focus, state):
            deficit = max(deficit, 1)
        return (
            0 if self._is_last_chance(focus, state) else 1,
            0 if required_custom and self._find_pending_custom_question(focus, state) is not None else 1,
            0 if focus.required else 1,
            -deficit,
            -focus.weight,
            index,
        )
