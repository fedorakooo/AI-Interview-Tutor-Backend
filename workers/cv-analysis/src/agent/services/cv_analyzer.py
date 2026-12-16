from logging import Logger

from ai_providers import (
    AiAgent,
    AiError,
    AiModels,
    AiQuotaExceededError,
    AiRateLimitError,
    AiTimeoutError,
    AiUnavailableError,
    OutputMode,
)
from shared_models.cv.cv_data import CVData

from src.agent.interfaces.cv_analyzer import ICVAnalyzer
from src.agent.prompts.cv_parser import SYSTEM_CV_PARSER_PROMPT
from src.domain.errors.cv_analysis import CVAnalysisError, LLMParseError, LLMRateLimitError, TransientAnalysisError


class CVAnalyzer(ICVAnalyzer):
    """Parses resume content into a structured CVData object using an LLM."""

    def __init__(self, models: AiModels, temperature: float, logger: Logger) -> None:
        self.logger = logger
        # An invalid reply is not corrected in the same run: the consumer retries the whole job.
        self._agent: AiAgent[None, CVData] = AiAgent(
            models,
            name="cv_analyzer",
            instructions=SYSTEM_CV_PARSER_PROMPT,
            output_type=CVData,
            temperature=temperature,
            output_mode=OutputMode.JSON_SCHEMA,
            output_retries=0,
        )

    async def analyze(self, content: str, operation_id: str) -> CVData:
        try:
            result = await self._agent.run(f"Resume Text:\n\n{content}", operation_id=operation_id)
        except AiError as exc:
            self.logger.error("CV extraction failed (%s)", exc)
            raise self._to_domain_error(exc) from exc
        if not any(result.output.model_dump().values()):
            raise LLMParseError("LLM response contained no CV information")
        return result.output

    @staticmethod
    def _to_domain_error(error: AiError) -> CVAnalysisError:
        match error:
            case AiRateLimitError() | AiQuotaExceededError():
                return LLMRateLimitError("The LLM provider limit is reached")
            case AiTimeoutError() | AiUnavailableError():
                return TransientAnalysisError("The LLM provider is not available")
            case _:
                return LLMParseError("The LLM returned no valid CV data")
