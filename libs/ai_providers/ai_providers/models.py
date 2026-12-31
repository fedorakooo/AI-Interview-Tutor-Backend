import asyncio
import time
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import ModelMessage, ModelResponse, ModelSettings, RunContext
from pydantic_ai.exceptions import ModelAPIError, UserError
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings, OpenRouterProviderConfig
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.usage import RequestUsage

from ai_providers.errors import AiConfigurationError, AiError, AiTimeoutError, to_ai_error
from ai_providers.settings import AiProviderSettings
from ai_providers.usage import CallOutcome, IUsageRecorder, LogUsageRecorder, ModelCall

OPENAI_URL = "https://api.openai.com/v1"
OPENROUTER_URL = "https://openrouter.ai/api/v1"


@dataclass(frozen=True)
class ConfiguredModel:
    provider: str
    name: str
    model: Model


@dataclass
class Operation:
    """Collects the model calls of one agent run."""

    id: str
    agent: str
    recorder: IUsageRecorder
    calls: list[ModelCall] = field(default_factory=list)

    def add(
        self,
        configured: ConfiguredModel,
        outcome: CallOutcome,
        started_at: float,
        usage: RequestUsage | None,
        error: str | None = None,
    ) -> None:
        call = ModelCall(
            operation_id=self.id,
            agent=self.agent,
            provider=configured.provider,
            model=configured.name,
            outcome=outcome,
            duration_ms=round((time.monotonic() - started_at) * 1000),
            input_tokens=(usage.input_tokens or None) if usage else None,
            output_tokens=(usage.output_tokens or None) if usage else None,
            error=error,
        )
        self.calls.append(call)
        self.recorder.record(call)

    def add_error(
        self,
        configured: ConfiguredModel,
        error: BaseException,
        started_at: float,
        usage: RequestUsage | None,
        limit: float | None = None,
    ) -> None:
        # The SDK enforces a time limit by cancelling the call, and raises its timeout error only outside of it.
        timed_out = limit is not None and time.monotonic() - started_at >= limit * 0.99
        if isinstance(error, asyncio.CancelledError) and timed_out:
            self.add(configured, CallOutcome.FAILED, started_at, usage, AiTimeoutError.code)
        elif isinstance(error, Exception):
            translated = to_ai_error(error)
            code = translated.code if translated else type(error).__name__
            self.add(configured, CallOutcome.FAILED, started_at, usage, code)
        else:
            self.add(configured, CallOutcome.CANCELLED, started_at, usage)


class MeteredModel(WrapperModel):
    """Adds every call to the wrapped model to an operation."""

    def __init__(self, configured: ConfiguredModel, operation: Operation) -> None:
        super().__init__(configured.model)
        self._configured = configured
        self._operation = operation

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        started_at = time.monotonic()
        try:
            response = await super().request(messages, model_settings, model_request_parameters)
        except BaseException as exc:
            limit = (model_settings or {}).get("request_timeout")
            self._operation.add_error(self._configured, exc, started_at, None, limit)
            raise
        self._operation.add(self._configured, CallOutcome.COMPLETED, started_at, response.usage)
        return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        started_at = time.monotonic()
        response: StreamedResponse | None = None
        try:
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as response:
                yield response
        except BaseException as exc:
            limit = (model_settings or {}).get("first_event_timeout") if response is None else None
            self._operation.add_error(self._configured, exc, started_at, response.usage if response else None, limit)
            raise
        self._operation.add(self._configured, CallOutcome.COMPLETED, started_at, response.usage)


class AiModels:
    """A primary model and its fallbacks, written as "provider:model" and separated by commas.

    The providers are openai (Responses API), openai-chat (Chat Completions API), openrouter and google.
    """

    def __init__(
        self, specs: str | Sequence[str], settings: AiProviderSettings, recorder: IUsageRecorder | None = None
    ) -> None:
        items = specs.split(",") if isinstance(specs, str) else specs
        self._specs = [item.strip() for item in items if item.strip()]
        self._settings = settings
        self._models: list[ConfiguredModel] | None = None
        self.recorder = recorder or LogUsageRecorder()

    def ensure_configured(self) -> None:
        """Raise AiConfigurationError when a model is unknown or its key is missing."""
        self._get_configured()

    def create_for_operation(self, operation: Operation) -> Model:
        metered = [MeteredModel(configured, operation) for configured in self._get_configured()]
        if len(metered) == 1:
            return metered[0]
        return FallbackModel(*metered, fallback_on=(ModelAPIError, AiError))

    def build_call_settings(self, *, stream: bool) -> ModelSettings:
        settings = ModelSettings(
            timeout=self._settings.ai_attempt_timeout_seconds, max_retries=self._settings.ai_max_retries
        )
        if stream:
            settings["first_event_timeout"] = self._settings.ai_first_token_timeout_seconds
        else:
            settings["request_timeout"] = self._settings.ai_call_timeout_seconds
        return settings

    def _get_configured(self) -> list[ConfiguredModel]:
        if self._models is None:
            self._models = self._create()
        return self._models

    def _create(self) -> list[ConfiguredModel]:
        if not self._specs:
            raise AiConfigurationError("At least one model must be configured")
        return [self._create_model(spec) for spec in self._specs]

    def _create_model(self, spec: str) -> ConfiguredModel:
        provider, _, name = spec.partition(":")
        builders: dict[str, tuple[str, Callable[[str], Model]]] = {
            "openai": (self._settings.openai_api_key, self._create_openai_responses),
            "openai-chat": (self._settings.openai_api_key, self._create_openai_chat),
            "openrouter": (self._settings.openrouter_api_key, self._create_openrouter),
            "google": (self._settings.google_api_key, self._create_google),
        }
        if provider not in builders or not name:
            raise AiConfigurationError(f"Unknown model {spec!r}, expected provider:model with {', '.join(builders)}")
        key, build = builders[provider]
        provider = "openai" if provider == "openai-chat" else provider
        if not key:
            raise AiConfigurationError(f"{provider.upper()}_API_KEY is required for the model {spec!r}")
        try:
            return ConfiguredModel(provider, name, build(name))
        except UserError as exc:
            raise AiConfigurationError(f"The model {spec!r} is not valid: {exc}") from exc

    def _create_openai_provider(self) -> OpenAIProvider:
        return OpenAIProvider(
            base_url=self._settings.openai_base_url or OPENAI_URL, api_key=self._settings.openai_api_key
        )

    def _create_openai_responses(self, name: str) -> Model:
        return OpenAIResponsesModel(name, provider=self._create_openai_provider())

    def _create_openai_chat(self, name: str) -> Model:
        return OpenAIChatModel(name, provider=self._create_openai_provider())

    def _create_openrouter(self, name: str) -> Model:
        provider = OpenRouterProvider(
            base_url=self._settings.openrouter_base_url or OPENROUTER_URL, api_key=self._settings.openrouter_api_key
        )
        routing = OpenRouterProviderConfig(data_collection=self._settings.openrouter_data_collection)
        if self._settings.openrouter_zdr:
            routing["zdr"] = True
        # OpenRouter takes a JSON schema for any upstream model, also for those the SDK has no profile of.
        return OpenRouterModel(
            name,
            provider=provider,
            profile=ModelProfile(supports_json_schema_output=True),
            settings=OpenRouterModelSettings(openrouter_provider=routing),
        )

    def _create_google(self, name: str) -> Model:
        provider = GoogleProvider(
            api_key=self._settings.google_api_key, base_url=self._settings.google_base_url or None
        )
        return GoogleModel(name, provider=provider)
