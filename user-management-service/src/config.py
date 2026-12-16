from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PostgresSettings(BaseSettings):
    """Postgres connection settings."""

    user: str
    host: str
    port: str
    name: str
    password: str

    @property
    def url(self) -> str:
        return f"postgresql+asyncpg://{self.user}:{self.password}" f"@{self.host}:{self.port}/{self.name}"

    model_config = SettingsConfigDict(env_prefix="POSTGRES_", env_file=".env", extra="ignore")


class SQLAlchemySettings(BaseSettings):
    """SQLAlchemy configuration settings."""

    echo: bool = False
    pool_size: int = 5
    max_overflow: int = 10
    expire_on_commit: bool = False


class LoggerSettings(BaseSettings):
    """Logging configuration settings."""

    logging_config: dict[str, Any] = {}

    @classmethod
    def load_from_yaml(cls, file_path: str = "config.yaml") -> dict[str, Any]:
        """Load logging configuration from YAML file."""
        path = Path(file_path)
        if not path.exists():
            return {}

        with path.open() as f:
            config = yaml.safe_load(f)
            return config.get("logger", {})


class JWTSettings(BaseSettings):
    """JWT settings."""

    public_key: str
    private_key: str

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class AssessmentSettings(BaseSettings):
    """Secrets and fixed policy for the employer assessment flow."""

    invitation_token_pepper: str = ""
    invitation_ttl_hours: int = 48
    candidate_attempt_token_expire_minutes: int = 240
    candidate_interview_token_expire_minutes: int = 30
    retention_job_enabled: bool = True
    retention_job_interval_seconds: int = 3600
    retention_batch_size: int = 20
    # Required for service-to-service routes.  An empty value deliberately
    # disables those routes rather than creating a development backdoor.
    internal_service_token: str = ""

    model_config = SettingsConfigDict(env_prefix="ASSESSMENT_", env_file=".env", extra="ignore")


class InterviewServiceSettings(BaseSettings):
    """Location of the interview service internal API."""

    url: str = "http://interview-service:8001"
    timeout_seconds: float = 30.0

    model_config = SettingsConfigDict(env_prefix="INTERVIEW_SERVICE_", env_file=".env", extra="ignore")


class PlatformCoreSettings(BaseSettings):
    """Location of the internal API of Platform Core."""

    url: str = "http://platform-core:8000"
    timeout_seconds: float = 10.0

    model_config = SettingsConfigDict(env_prefix="PLATFORM_CORE_", env_file=".env", extra="ignore")


class S3Settings(BaseSettings):
    """S3 connection settings."""

    access_key: str = ""
    secret_access_key: str = ""
    endpoint_url: str = "http://localstack:4566"
    bucket_name: str = "cv-uploads"
    region_name: str = "us-east-1"
    cv_max_upload_bytes: int = 10 * 1024 * 1024

    model_config = SettingsConfigDict(env_prefix="S3_", env_file=".env", extra="ignore")


class RabbitMQSettings(BaseSettings):
    """RabbitMQ connection settings."""

    port: int
    host: str
    user: str
    password: str

    cv_analyzer_queue_name: str = "cv-analyze-stream"
    cv_results_queue_name: str = "user-management.cv-results"
    assessment_completed_queue_name: str = "assessment-completed"
    employer_notification_queue_name: str = "employer-notification-requested"
    notifications_queue_name: str = "notifications-stream"

    timeout: float = 30

    @property
    def url(self) -> str:
        return f"amqp://{self.user}:{self.password}@{self.host}:{self.port}/"

    model_config = SettingsConfigDict(env_prefix="RABBITMQ_", env_file=".env", extra="ignore")


class Settings(BaseSettings):
    """Application settings container."""

    environment: str = "development"
    debug: bool = True
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://localhost"])

    postgres_settings: PostgresSettings = PostgresSettings()
    sql_alchemy_settings: SQLAlchemySettings = SQLAlchemySettings()
    logger_settings: LoggerSettings = LoggerSettings()
    jwt_settings: JWTSettings = JWTSettings()
    rabbitmq_settings: RabbitMQSettings = RabbitMQSettings()
    assessment_settings: AssessmentSettings = AssessmentSettings()
    interview_service_settings: InterviewServiceSettings = InterviewServiceSettings()
    platform_core_settings: PlatformCoreSettings = PlatformCoreSettings()
    s3_settings: S3Settings = S3Settings()

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    def __init__(self) -> None:
        super().__init__()
        self.logger_settings.logging_config = LoggerSettings.load_from_yaml()


settings = Settings()
