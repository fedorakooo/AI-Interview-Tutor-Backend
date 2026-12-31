import pytest
from ai_providers import AiConfigurationError, AiModels, AiProviderSettings
from src.agent.models import create_models, get_analysis_temperature
from src.config import Settings

KEYS = {"OPENAI_API_KEY": "stub", "OPENROUTER_API_KEY": "stub", "GOOGLE_API_KEY": "stub"}


def settings_of(monkeypatch: pytest.MonkeyPatch, **variables: str) -> Settings:
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    return Settings(ai_provider_settings=AiProviderSettings())


def described(models: AiModels) -> list[tuple[str, str, str]]:
    return [(item.provider, item.name, type(item.model).__name__) for item in models._get_configured()]


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("openai", ("openai", "gpt-4o-mini", "OpenAIChatModel")),
        ("openrouter", ("openrouter", "openai/gpt-4o-mini", "OpenRouterModel")),
        ("google", ("google", "gemini-2.0-flash", "GoogleModel")),
    ],
)
def test_every_provider_can_be_selected(
    monkeypatch: pytest.MonkeyPatch, provider: str, expected: tuple[str, str, str]
) -> None:
    models = create_models(settings_of(monkeypatch, LLM_PROVIDER=provider, **KEYS))

    assert described(models) == [expected]


def test_fallback_models_follow_the_primary_one(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_of(
        monkeypatch, LLM_PROVIDER="openai", ANALYZE_LLM_FALLBACK_MODELS="google:gemini-2.0-flash", **KEYS
    )

    assert [item[0] for item in described(create_models(settings))] == ["openai", "google"]


@pytest.mark.parametrize(
    ("variables", "expected"),
    [
        ({"OPENAI_BASE_URL": "http://fake-llm:8080/v1"}, "http://fake-llm:8080/v1/"),
        (
            {"OPENAI_BASE_URL": "http://one/v1", "OPENAI_LLM__MODEL": "m", "OPENAI_LLM__API_BASE": "http://two/v1"},
            "http://two/v1/",
        ),
        ({"LLM_PROVIDER": "openrouter"}, "https://openrouter.ai/api/v1/"),
        ({"LLM_PROVIDER": "openrouter", "OPENROUTER_BASE_URL": "http://four/v1"}, "http://four/v1/"),
        (
            {
                "LLM_PROVIDER": "openrouter",
                "OPENROUTER_LLM__MODEL": "openai/gpt-4o-mini",
                "OPENROUTER_LLM__API_BASE": "http://three/v1",
            },
            "http://three/v1/",
        ),
    ],
)
def test_addresses_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, variables: dict[str, str], expected: str
) -> None:
    models = create_models(settings_of(monkeypatch, **KEYS, **variables))

    assert models._get_configured()[0].model.base_url == expected


def test_a_missing_key_fails_at_start(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(AiConfigurationError, match="GOOGLE_API_KEY"):
        create_models(settings_of(monkeypatch, LLM_PROVIDER="google", GOOGLE_API_KEY=""))


def test_the_temperature_of_the_analysis_has_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    assert get_analysis_temperature(settings_of(monkeypatch)) == 0.2
    monkeypatch.setenv("ANALYZE_LLM__TEMPERATURE", "0.4")
    assert get_analysis_temperature(Settings()) == 0.4
