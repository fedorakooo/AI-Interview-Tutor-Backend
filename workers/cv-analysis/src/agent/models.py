from ai_providers import AiModels, AiProviderSettings

from src.config import LLMConfig, LLMProvider, Settings

# The Chat Completions API of OpenAI, which CV analysis has always used.
MODEL_PREFIXES = {
    LLMProvider.OPENAI: "openai-chat",
    LLMProvider.OPENROUTER: "openrouter",
    LLMProvider.GOOGLE: "google",
}


def _get_selected_llm(settings: Settings) -> LLMConfig:
    return {
        LLMProvider.OPENAI: settings.openai_llm,
        LLMProvider.OPENROUTER: settings.openrouter_llm,
        LLMProvider.GOOGLE: settings.google_llm,
    }[settings.llm_provider]


def create_models(settings: Settings) -> AiModels:
    """Build the model of LLM_PROVIDER with its fallbacks. Fail at start when one of them has no key."""
    providers: AiProviderSettings = settings.ai_provider_settings.model_copy(
        update={
            name: address
            for name, address in (
                ("openai_base_url", settings.openai_llm.api_base),
                ("openrouter_base_url", settings.openrouter_llm.api_base),
                ("google_base_url", settings.google_llm.api_base),
            )
            if address
        }
    )
    primary = f"{MODEL_PREFIXES[settings.llm_provider]}:{_get_selected_llm(settings).model}"
    models = AiModels([primary, *settings.analyze_llm_fallback_models.split(",")], providers)
    models.ensure_configured()
    return models


def get_analysis_temperature(settings: Settings) -> float:
    return settings.analyze_llm_temperature or _get_selected_llm(settings).temperature
