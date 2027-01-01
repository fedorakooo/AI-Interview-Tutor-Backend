import pytest
from ai_providers import AiConfigurationError, AiModels, AiProviderSettings
from ai_providers.models import ConfiguredModel, Operation
from ai_providers.testing import FakeUsageRecorder
from pydantic_ai.models.fallback import FallbackModel


def configured(models: AiModels) -> list[ConfiguredModel]:
    return models._get_configured()


def test_specs_select_the_provider_and_the_api(settings: AiProviderSettings) -> None:
    models = configured(
        AiModels(
            " openai:gpt-4o-mini , openai-chat:gpt-4o-mini, openrouter:openai/gpt-4o-mini, google:gemini-2.0-flash ,",
            settings,
        )
    )

    assert [(model.provider, model.name, type(model.model).__name__) for model in models] == [
        ("openai", "gpt-4o-mini", "OpenAIResponsesModel"),
        ("openai", "gpt-4o-mini", "OpenAIChatModel"),
        ("openrouter", "openai/gpt-4o-mini", "OpenRouterModel"),
        ("google", "gemini-2.0-flash", "GoogleModel"),
    ]


def test_empty_addresses_mean_the_public_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_BASE_URL", "OPENROUTER_BASE_URL", "GOOGLE_BASE_URL"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setenv("OPENROUTER_API_KEY", "stub")
    settings = AiProviderSettings(_env_file=None)

    urls = [
        str(model.model.base_url)
        for model in configured(AiModels("openai:gpt-4o-mini,openrouter:openai/gpt-4o-mini", settings))
    ]

    assert urls == ["https://api.openai.com/v1/", "https://openrouter.ai/api/v1/"]


def test_the_environment_sets_the_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://fake-llm:8080/v1")

    (model,) = configured(AiModels("openai:gpt-4o-mini", AiProviderSettings(_env_file=None)))

    assert model.model.base_url == "http://fake-llm:8080/v1/"


def test_the_environment_sets_the_treatment_of_data(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENROUTER_DATA_COLLECTION", "OPENROUTER_ZDR"):
        monkeypatch.setenv(name, "")
    default = AiProviderSettings(_env_file=None)
    assert (default.openrouter_data_collection, default.openrouter_zdr) == ("deny", False)

    monkeypatch.setenv("OPENROUTER_DATA_COLLECTION", "allow")
    monkeypatch.setenv("OPENROUTER_ZDR", "true")
    changed = AiProviderSettings(_env_file=None)
    assert (changed.openrouter_data_collection, changed.openrouter_zdr) == ("allow", True)


def test_one_model_needs_no_fallback_wrapper(settings: AiProviderSettings) -> None:
    operation = Operation("operation", "agent", FakeUsageRecorder())

    assert not isinstance(AiModels("openai:gpt-4o-mini", settings).create_for_operation(operation), FallbackModel)
    chain = AiModels(["openai:gpt-4o-mini", "google:gemini-2.0-flash"], settings).create_for_operation(operation)
    assert isinstance(chain, FallbackModel)


@pytest.mark.parametrize(
    ("specs", "message"),
    [
        ("", "At least one model"),
        ("gpt-4o-mini", "expected provider:model"),
        ("openai:", "expected provider:model"),
        ("anthropic:claude-haiku-5-5", "expected provider:model"),
        ("openrouter:gpt-4o-mini", "must be prefixed"),
    ],
)
def test_wrong_specs_are_reported_on_first_use(settings: AiProviderSettings, specs: str, message: str) -> None:
    models = AiModels(specs, settings)

    with pytest.raises(AiConfigurationError, match=message):
        models.ensure_configured()


@pytest.mark.parametrize(
    ("spec", "variable"),
    [
        ("openai:gpt-4o-mini", "OPENAI_API_KEY"),
        ("openai-chat:gpt-4o-mini", "OPENAI_API_KEY"),
        ("openrouter:openai/gpt-4o-mini", "OPENROUTER_API_KEY"),
        ("google:gemini-2.0-flash", "GOOGLE_API_KEY"),
    ],
)
def test_a_missing_key_names_its_variable(monkeypatch: pytest.MonkeyPatch, spec: str, variable: str) -> None:
    monkeypatch.setenv(variable, "")

    with pytest.raises(AiConfigurationError, match=variable):
        AiModels(spec, AiProviderSettings(_env_file=None)).ensure_configured()
