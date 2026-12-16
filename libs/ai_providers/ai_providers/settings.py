from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AiProviderSettings(BaseSettings):
    """Credentials and call limits. An empty base URL means the public address of the provider."""

    openai_api_key: str = ""
    openai_base_url: str = ""
    openrouter_api_key: str = ""
    openrouter_base_url: str = ""
    google_api_key: str = ""
    google_base_url: str = ""

    # One attempt, and one call to one model with all its retries. A streamed call has no total limit,
    # only a limit for its first text.
    ai_attempt_timeout_seconds: float = Field(default=120.0, gt=0)
    ai_call_timeout_seconds: float = Field(default=300.0, gt=0)
    ai_first_token_timeout_seconds: float = Field(default=60.0, gt=0)
    ai_max_retries: int = Field(default=2, ge=0)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
