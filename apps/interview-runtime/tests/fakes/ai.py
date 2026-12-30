import asyncio
from collections.abc import AsyncGenerator, Callable

from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.interfaces.ai.hint_writer import IHintWriter
from src.domain.interfaces.ai.interviewer_agent import IInterviewerAgent
from src.domain.value_objects.ask_focus import AskFocus
from src.domain.value_objects.ask_intro import AskIntro
from src.domain.value_objects.evaluation_request import EvaluationRequest
from src.domain.value_objects.evaluation_result import EvaluationResult
from src.domain.value_objects.evidence_draft import EvidenceDraft
from src.domain.value_objects.hint_request import HintRequest
from src.domain.value_objects.interviewer_request import InterviewerRequest


class ScriptedEvaluator(IAnswerEvaluator):
    def __init__(self, result: Callable[[EvaluationRequest], EvaluationResult] | None = None) -> None:
        self.requests: list[EvaluationRequest] = []
        self.fail = False
        self._result = result or self._default_result

    @staticmethod
    def _default_result(request: EvaluationRequest) -> EvaluationResult:
        focus = request.target_focus
        return EvaluationResult(
            answer_was_complete=True,
            evidence=(
                EvidenceDraft(
                    focus_id=focus.id,
                    level=EvidenceLevel.STRONG,
                    matched_signals=focus.strong_signals[:1],
                    quotes=(request.answer_text[:12],),
                    reasoning="Reasonable answer.",
                ),
            ),
            covered_must_cover=focus.must_cover[:1],
        )

    async def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        self.requests.append(request)
        if self.fail:
            raise RuntimeError("model unavailable")
        return self._result(request)


class ScriptedInterviewer(IInterviewerAgent):
    def __init__(self) -> None:
        self.requests: list[InterviewerRequest] = []
        self.empty = False
        self.fail = False
        self.open_streams = 0
        self.chunks: tuple[str, ...] | None = None
        # Holds every reply after its first part until a test opens it.
        self.gate: asyncio.Event | None = None

    async def stream_message(self, request: InterviewerRequest) -> AsyncGenerator[str, None]:
        self.requests.append(request)
        if self.fail:
            raise RuntimeError("model unavailable")
        if self.empty:
            return
        action = request.action
        subject = (
            action.focus_id if isinstance(action, AskFocus) else "intro" if isinstance(action, AskIntro) else "end"
        )
        self.open_streams += 1
        try:
            if self.chunks is not None:
                for chunk in self.chunks:
                    yield chunk
                return
            yield f"Question about {subject}"
            if self.gate is not None:
                await self.gate.wait()
            yield " please."
        finally:
            self.open_streams -= 1


class ScriptedHintWriter(IHintWriter):
    def __init__(self, text: str = "Think about what happens under load first.") -> None:
        self.text = text
        self.requests: list[HintRequest] = []
        self.fail = False

    async def write(self, request: HintRequest) -> str:
        self.requests.append(request)
        if self.fail:
            raise RuntimeError("model unavailable")
        return self.text
