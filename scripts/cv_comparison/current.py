import logging
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ai_providers import AiModels, AiProviderSettings

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workers/cv-analysis"))

from src.agent.services.cv_analyzer import CVAnalyzer  # noqa: E402


def create_analyze(
    provider: str, model: str, api_key: str, base_url: str | None, temperature: float
) -> Callable[[str], Awaitable[Any]]:
    settings = AiProviderSettings(
        _env_file=None, **{f"{provider}_api_key": api_key, f"{provider}_base_url": base_url or ""}
    )
    prefix = "openai-chat" if provider == "openai" else provider
    analyzer = CVAnalyzer(AiModels(f"{prefix}:{model}", settings), temperature, logging.getLogger("cv_comparison"))
    return lambda content: analyzer.analyze(content, operation_id="comparison")
