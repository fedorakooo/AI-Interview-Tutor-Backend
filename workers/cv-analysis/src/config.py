from enum import Enum

from ai_providers import AiProviderSettings
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMProvider(str, Enum):
    OPENAI = "openai"
    OPENROUTER = "openrouter"
    GOOGLE = "google"


class LLMConfig(BaseSettings):
    model: str
    temperature: float = 0.6
    api_base: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class S3Settings(BaseSettings):
    """S3 connection settings."""

    access_key: str = "test"
    secret_access_key: SecretStr = SecretStr("test")
    endpoint_url: str = "http://localstack:4566"
    bucket_name: str = "cv-uploads"
    region_name: str = "us-east-1"
    cv_max_upload_bytes: int = 10 * 1024 * 1024

    model_config = SettingsConfigDict(env_prefix="S3_", env_file=".env", extra="ignore")


class RabbitMQSettings(BaseSettings):
    """RabbitMQ connection settings."""

    host: str = "rabbitmq"
    port: int = 5672
    user: str
    password: SecretStr
    cv_analyzer_queue_name: str = "cv-analyze-stream"

    model_config = SettingsConfigDict(env_prefix="RABBITMQ_", env_file=".env", extra="ignore")


class DoclingSettings(BaseSettings):
    """Docling PDF extraction settings."""

    do_ocr: bool = True
    do_table_structure: bool = True

    model_config = SettingsConfigDict(env_prefix="DOCLING_", env_file=".env", extra="ignore")


class Settings(BaseSettings):
    """Application settings container."""

    log_level: str = "INFO"
    llm_provider: LLMProvider = LLMProvider.OPENAI

    openai_llm: LLMConfig = Field(default_factory=lambda: LLMConfig(model="gpt-4o-mini"))

    openrouter_llm: LLMConfig = Field(default_factory=lambda: LLMConfig(model="openai/gpt-4o-mini"))

    google_llm: LLMConfig = Field(default_factory=lambda: LLMConfig(model="gemini-2.0-flash"))

    analyze_llm_temperature: float | None = Field(default=0.2, validation_alias="ANALYZE_LLM__TEMPERATURE")
    analyze_llm_fallback_models: str = ""

    ai_provider_settings: AiProviderSettings = Field(default_factory=AiProviderSettings)
    s3_settings: S3Settings = Field(default_factory=S3Settings)
    rabbitmq_settings: RabbitMQSettings = Field(default_factory=RabbitMQSettings)
    docling_settings: DoclingSettings = Field(default_factory=DoclingSettings)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_nested_delimiter="__",
        extra="ignore",
    )
