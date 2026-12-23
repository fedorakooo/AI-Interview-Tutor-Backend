from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class PostgresSettings(BaseSettings):
    """PostgreSQL connection settings."""

    host: str
    port: int = 5432
    user: str
    password: SecretStr
    name: str
    pool_size: int = 5
    max_overflow: int = 10

    @property
    def url(self) -> URL:
        return self.url_for(self.user, self.password)

    def url_for(self, user: str, password: SecretStr) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=user,
            password=password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.name,
        )

    model_config = SettingsConfigDict(env_prefix="POSTGRES_", env_file=".env", extra="ignore")


class PostgresServiceSettings(BaseSettings):
    """The role of the background work of all workspaces. It has no default, or that work would silently see no rows."""

    user: str
    password: SecretStr
    pool_size: int = 5
    max_overflow: int = 5

    model_config = SettingsConfigDict(env_prefix="POSTGRES_SERVICE_", env_file=".env", extra="ignore")


class RedisSettings(BaseSettings):
    """Redis connection settings."""

    host: str
    port: int = 6379
    user: str
    password: SecretStr

    model_config = SettingsConfigDict(env_prefix="REDIS_", env_file=".env", extra="ignore")


class RabbitMQSettings(BaseSettings):
    """RabbitMQ connection settings."""

    host: str
    port: int = 5672
    user: str
    password: SecretStr

    # The workers read these queues.
    send_email_queue_name: str = "send-email-requested"
    cv_analyzer_queue_name: str = "cv-analyze-stream"
    report_writer_queue_name: str = "report-texts-requested"
    text_writer_queue_name: str = "text-requested"
    # Core reads these queues.
    cv_results_queue_name: str = "platform-core.cv-results"
    interview_events_queue_name: str = "platform-core.interview-events"
    finished_interviews_queue_name: str = "platform-core.finished-interviews"
    report_results_queue_name: str = "platform-core.report-results"
    source_matches_queue_name: str = "platform-core.source-matches"

    model_config = SettingsConfigDict(env_prefix="RABBITMQ_", env_file=".env", extra="ignore")


class S3Settings(BaseSettings):
    """The storage of the CV files."""

    endpoint_url: str = "http://localstack:4566"
    access_key: str = ""
    secret_access_key: SecretStr = SecretStr("")
    bucket_name: str = "cv-uploads"
    region_name: str = "us-east-1"

    model_config = SettingsConfigDict(env_prefix="S3_", env_file=".env", extra="ignore")


class JWTSettings(BaseSettings):
    """The key pair that signs access, refresh and account link tokens."""

    public_key: str
    private_key: SecretStr

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class FrontendSettings(BaseSettings):
    """Pages of the web application that emails and OAuth providers lead to."""

    reset_password_url: str = "http://localhost:3000/reset-password"
    verify_email_url: str = "http://localhost:3000/verify-email"
    workspace_invitation_url: str = "http://localhost:3000/workspace-invitation"
    workspace_plan_url: str = "http://localhost:3000/workspace-plan"
    interview_report_url: str = "http://localhost:3000/interview-report"
    sign_in_url: str = "http://localhost:3000/login"
    oauth_callback_url: str = "http://localhost:3000/oauth/callback"

    model_config = SettingsConfigDict(env_prefix="FRONTEND_", env_file=".env", extra="ignore")


class OAuthSettings(BaseSettings):
    """Credentials of the OAuth clients. A provider without them is off."""

    google_oauth_client_id: str = ""
    google_oauth_client_secret: SecretStr = SecretStr("")
    github_oauth_client_id: str = ""
    github_oauth_client_secret: SecretStr = SecretStr("")

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class BillingSettings(BaseSettings):
    """The numbers of the plans. 20 interviews per seat is preliminary until the cost of an interview is measured."""

    trial_interviews: int = Field(default=3, ge=0)
    pro_interviews: int = Field(default=30, ge=0)
    team_pilot_interviews: int = Field(default=10, ge=0)
    team_pilot_seats: int = Field(default=5, ge=1)
    team_pilot_days: int = Field(default=30, ge=1)
    team_interviews_per_seat: int = Field(default=20, ge=0)

    model_config = SettingsConfigDict(env_prefix="BILLING_", env_file=".env", extra="ignore")


class TrainingSettings(BaseSettings):
    """The model that drafts a template from text. Its keys and the limits of one call are in AiProviderSettings."""

    draft_models: str = "openai:gpt-4o-mini"
    # The gateway waits 60 seconds for an answer, so the whole generation must end before.
    draft_timeout_seconds: float = Field(default=50, gt=0)
    # One person can ask for this many drafts in any period of this length. A failed draft counts too.
    draft_limit: int = Field(default=5, ge=1)
    draft_limit_minutes: int = Field(default=60, ge=1)
    # How long a person can think about the topics before the draft of the interview is deleted.
    interview_draft_lifetime_minutes: int = Field(default=60, ge=1)

    model_config = SettingsConfigDict(env_prefix="TRAINING_", env_file=".env", extra="ignore", env_ignore_empty=True)


class LearningSettings(BaseSettings):
    """The model that finds a close topic of the source catalogue. It works in the background, never in a request."""

    match_models: str = "openai:gpt-4o-mini"
    match_timeout_seconds: float = Field(default=60, gt=0)

    model_config = SettingsConfigDict(env_prefix="LEARNING_", env_file=".env", extra="ignore", env_ignore_empty=True)


class InterviewRuntimeSettings(BaseSettings):
    """The internal API of Interview Runtime. It takes the common token of the internal services."""

    url: str = "http://interview-service:8001"
    timeout_seconds: float = Field(default=10, gt=0)

    model_config = SettingsConfigDict(env_prefix="INTERVIEW_RUNTIME_", env_file=".env", extra="ignore")


class ExtensionSettings(BaseSettings):
    """External packages that Core loads at the start. The migration job reads them too."""

    extensions: list[str] = Field(default_factory=list)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class Settings(ExtensionSettings):
    """Application settings container."""

    debug: bool = False
    # The self-hosted installation: one organization, no plans, and the usage is counted but never limited.
    single_organization: bool = False
    log_level: str = "INFO"
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://localhost"])
    readiness_timeout_seconds: float = 2.0
    # The services send it to the /api/internal of each other. An empty value closes these routes.
    internal_service_token: SecretStr = SecretStr("")

    postgres: PostgresSettings = Field(default_factory=PostgresSettings)
    postgres_service: PostgresServiceSettings = Field(default_factory=PostgresServiceSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    rabbitmq: RabbitMQSettings = Field(default_factory=RabbitMQSettings)
    s3: S3Settings = Field(default_factory=S3Settings)
    jwt: JWTSettings = Field(default_factory=JWTSettings)
    frontend: FrontendSettings = Field(default_factory=FrontendSettings)
    oauth: OAuthSettings = Field(default_factory=OAuthSettings)
    billing: BillingSettings = Field(default_factory=BillingSettings)
    training: TrainingSettings = Field(default_factory=TrainingSettings)
    learning: LearningSettings = Field(default_factory=LearningSettings)
    interview_runtime: InterviewRuntimeSettings = Field(default_factory=InterviewRuntimeSettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
