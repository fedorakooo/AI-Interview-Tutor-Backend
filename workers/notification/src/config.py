from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class RabbitMQSettings(BaseSettings):
    """RabbitMQ connection settings."""

    host: str = "rabbitmq"
    port: int = 5672
    user: str
    password: SecretStr
    send_email_queue_name: str = "send-email-requested"

    model_config = SettingsConfigDict(env_prefix="RABBITMQ_", env_file=".env", extra="ignore")


class PostgresSettings(BaseSettings):
    """The worker uses only the ``notification`` schema. Its role cannot change the tables."""

    host: str = "postgres"
    port: int = 5432
    user: str = "notification_app"
    password: SecretStr
    name: str

    model_config = SettingsConfigDict(env_prefix="POSTGRES_", env_file=".env", extra="ignore")


class SESSettings(BaseSettings):
    """AWS SES connection settings."""

    aws_access_key: SecretStr
    aws_secret_access_key: SecretStr
    aws_region: str
    sender_email: str

    model_config = SettingsConfigDict(env_prefix="SES_", env_file=".env", extra="ignore")


class Settings(BaseSettings):
    """Application settings container."""

    log_level: str = "INFO"
    rabbitmq: RabbitMQSettings = Field(default_factory=RabbitMQSettings)
    postgres: PostgresSettings = Field(default_factory=PostgresSettings)
    ses: SESSettings = Field(default_factory=SESSettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
