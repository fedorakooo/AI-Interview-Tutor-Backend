from ai_providers import AiAgent, AiError, AiModels, AiOutputError, CallOutcome, OutputMode
from pydantic import ValidationError
from shared_models.assessment import ReportTexts, ReportTextsInput, ReportTopicText

from src.agent.prompts import INSTRUCTIONS, PROMPT_VERSION, render_report
from src.agent.schemas import ReportTextsSchema
from src.application.errors import WritingError
from src.application.interfaces import IReportWriter, WrittenTexts


class ReportWriter(IReportWriter):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[None, ReportTextsSchema] = AiAgent(
            models,
            name="report_writer",
            instructions=INSTRUCTIONS,
            output_type=ReportTextsSchema,
            temperature=0.3,
            output_mode=OutputMode.JSON_SCHEMA,
        )

    async def write(self, report: ReportTextsInput) -> WrittenTexts:
        try:
            result = await self._agent.run(render_report(report), operation_id=str(report.session_id))
        except AiError as error:
            # Another attempt can give a valid reply, so only the other lasting failures are final.
            is_retryable = error.retryable or isinstance(error, AiOutputError)
            raise WritingError(error.code, retryable=is_retryable, calls=error.calls) from None
        try:
            texts = _to_texts(result.output)
        except ValidationError:
            raise WritingError("INVALID_TEXTS", retryable=True, calls=result.calls) from None
        if sorted(item.topic_id for item in texts.topics) != sorted(topic.topic_id for topic in report.topics):
            raise WritingError("WRONG_TOPICS", retryable=True, calls=result.calls)
        author = [call for call in result.calls if call.outcome == CallOutcome.COMPLETED][-1]
        return WrittenTexts(texts, PROMPT_VERSION, f"{author.provider}:{author.model}", result.calls)


def _to_texts(output: ReportTextsSchema) -> ReportTexts:
    """PostgreSQL cannot store the NUL character."""
    return ReportTexts(
        summary=output.summary.replace("\x00", ""),
        topics=[
            ReportTopicText(
                topic_id=item.topic_id,
                explanation=item.explanation.replace("\x00", ""),
                improvement=item.improvement.replace("\x00", ""),
            )
            for item in output.topic_texts
        ],
    )
