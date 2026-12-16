import json
import logging
from pathlib import Path

import pytest
from ai_providers import (
    AiConfigurationError,
    AiError,
    AiOutputError,
    AiQuotaExceededError,
    AiRateLimitError,
    AiRequestRejectedError,
    AiTimeoutError,
    AiUnavailableError,
)
from ai_providers.testing import FakeAiModels
from shared_models.cv.cv_data import CVData
from src.agent.prompts.cv_parser import SYSTEM_CV_PARSER_PROMPT
from src.agent.services.cv_analyzer import CVAnalyzer
from src.domain.errors.cv_analysis import CVAnalysisError, LLMParseError, LLMRateLimitError, TransientAnalysisError

SYNTHETIC_CVS = sorted((Path(__file__).parents[2] / "fixtures/cv_samples/synthetic").glob("*.md"))


def build_analyzer(models: FakeAiModels) -> CVAnalyzer:
    return CVAnalyzer(models=models, temperature=0.2, logger=logging.getLogger("test.cv_analyzer"))


@pytest.mark.parametrize("path", SYNTHETIC_CVS, ids=lambda path: path.stem)
async def test_returns_every_field_of_a_synthetic_cv(path: Path) -> None:
    content = path.read_text(encoding="utf-8")
    expected = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    models = FakeAiModels([expected])

    result = await build_analyzer(models).analyze(content, operation_id="correlation-1")

    assert result.model_dump(mode="json") == expected
    assert SYSTEM_CV_PARSER_PROMPT.strip() in models.prompts[0]
    (call,) = models.recorder.calls
    assert (call.agent, call.operation_id) == ("cv_analyzer", "correlation-1")


def test_there_are_enough_synthetic_cvs() -> None:
    assert len(SYNTHETIC_CVS) >= 5


@pytest.mark.parametrize("content", ["Skills {Python}", "{", "{content}"])
async def test_braces_of_a_cv_reach_the_model_unchanged(content: str) -> None:
    models = FakeAiModels([{"user_name": "Jane Doe"}])

    await build_analyzer(models).analyze(content, operation_id="correlation-1")

    assert f"Resume Text:\\n\\n{content}" in models.prompts[0]


@pytest.mark.parametrize("reply", [{"user_name": "Jane Doe", "score": 100}, "I cannot do that.", {}, {"skills": []}])
async def test_a_reply_without_valid_cv_data_is_a_parse_error(reply: dict | str) -> None:
    models = FakeAiModels([reply])

    with pytest.raises(LLMParseError):
        await build_analyzer(models).analyze("Resume text", operation_id="correlation-1")

    assert len(models.recorder.calls) == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AiRateLimitError(), LLMRateLimitError),
        (AiQuotaExceededError(), LLMRateLimitError),
        (AiTimeoutError(), TransientAnalysisError),
        (AiUnavailableError(), TransientAnalysisError),
        (AiOutputError(), LLMParseError),
        (AiConfigurationError(), LLMParseError),
        # The words of the message must not matter.
        (AiRequestRejectedError("rate limit"), LLMParseError),
    ],
)
async def test_provider_errors_are_mapped_by_type(error: AiError, expected: type[CVAnalysisError]) -> None:
    with pytest.raises(CVAnalysisError) as caught:
        await build_analyzer(FakeAiModels([error])).analyze("Resume text", operation_id="correlation-1")

    assert type(caught.value) is expected


async def test_the_fallback_model_analyses_the_cv() -> None:
    models = FakeAiModels([AiUnavailableError()], [{"user_name": "Jane Doe"}])

    result = await build_analyzer(models).analyze("Resume text", operation_id="correlation-1")

    assert result == CVData(user_name="Jane Doe")
    assert [call.model for call in models.recorder.calls] == ["fake-1", "fake-2"]
