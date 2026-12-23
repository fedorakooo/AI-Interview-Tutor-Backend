from dataclasses import dataclass

from ai_providers import AiAgent, AiModels, OutputMode

from src.agents.answer_evaluator.mapper import EvaluationMapper
from src.agents.answer_evaluator.prompts import EVALUATOR_INSTRUCTIONS, render_evaluator_context
from src.agents.answer_evaluator.schemas import EvaluationResultSchema
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.value_objects.evaluation_request import EvaluationRequest
from src.domain.value_objects.evaluation_result import EvaluationResult
from src.domain.value_objects.focus_area import FocusArea
from src.domain.value_objects.interview_template import InterviewTemplate


@dataclass(frozen=True)
class EvaluatorDeps:
    template: InterviewTemplate
    target: FocusArea


class AnswerEvaluator(IAnswerEvaluator):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[EvaluatorDeps, EvaluationResultSchema] = AiAgent(
            models,
            name="answer_evaluator",
            instructions=EVALUATOR_INSTRUCTIONS,
            context=lambda deps: render_evaluator_context(deps.template, deps.target),
            output_type=EvaluationResultSchema,
            temperature=0.2,
            output_mode=OutputMode.JSON_SCHEMA,
        )

    async def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        prompt = f"Question:\n{request.question_text}\n\nCandidate answer:\n{request.answer_text}"
        deps = EvaluatorDeps(request.template, request.target_focus)
        result = await self._agent.run(prompt, deps, operation_id=request.operation_id)
        return EvaluationMapper.to_domain(result.output)
