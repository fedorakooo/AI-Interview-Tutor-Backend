from ai_providers import AiProviderSettings
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class RabbitMQSettings(BaseSettings):
    """RabbitMQ connection settings."""

    host: str = "rabbitmq"
    port: int = 5672
    user: str
    password: SecretStr
    report_writer_queue_name: str = "report-texts-requested"
    text_writer_queue_name: str = "text-requested"
    quiz_writer_queue_name: str = "quiz-requested"
    quiz_checker_queue_name: str = "quiz-answer-check-requested"

    model_config = SettingsConfigDict(env_prefix="RABBITMQ_", env_file=".env", extra="ignore")


class PlatformCoreSettings(BaseSettings):
    """The internal API with the input of the worker."""

    url: str = "http://platform-core:8000"
    internal_service_token: SecretStr
    timeout_seconds: float = Field(default=10, gt=0)

    model_config = SettingsConfigDict(env_prefix="PLATFORM_CORE_", env_file=".env", extra="ignore")


class Settings(BaseSettings):
    """Application settings container."""

    log_level: str = "INFO"
    # "provider:model" of the primary model and then of the fallbacks, separated by commas.
    report_models: str = "openai:gpt-4o-mini"
    # The models of the texts that other modules of Core ask for. Empty means the models of the reports.
    text_models: str = ""
    # The models that write the quizzes and check their open answers. Empty means the models of the reports.
    quiz_models: str = ""

    ai_provider: AiProviderSettings = Field(default_factory=AiProviderSettings)
    rabbitmq: RabbitMQSettings = Field(default_factory=RabbitMQSettings)
    platform_core: PlatformCoreSettings = Field(default_factory=PlatformCoreSettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
