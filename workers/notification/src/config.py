from enum import StrEnum
from typing import Self

from pydantic import Field, SecretStr, model_validator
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


class SMTPSecurity(StrEnum):
    # The connection must change to TLS before the login. There is no silent fallback to plain text.
    STARTTLS = "starttls"
    # TLS from the first byte.
    TLS = "tls"
    # Plain text, only for a relay inside the same trusted network.
    NONE = "none"


SMTP_PORTS = {SMTPSecurity.STARTTLS: 587, SMTPSecurity.TLS: 465, SMTPSecurity.NONE: 25}


class SMTPSettings(BaseSettings):
    """The mail server of the company. Without ``port`` the usual one for ``security`` is used."""

    host: str = Field(min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    security: SMTPSecurity = SMTPSecurity.STARTTLS
    user: str = ""
    password: SecretStr = SecretStr("")
    sender_email: str = Field(min_length=3)
    # The time of the whole attempt. It must be shorter than the reservation of a delivery, which lasts a minute.
    timeout_seconds: float = Field(default=30, gt=0, le=50)

    # The text of a wrong setting ends up in the log, and the input holds the password.
    model_config = SettingsConfigDict(
        env_prefix="SMTP_", env_file=".env", extra="ignore", env_ignore_empty=True, hide_input_in_errors=True
    )

    @property
    def actual_port(self) -> int:
        return self.port or SMTP_PORTS[self.security]

    @model_validator(mode="after")
    def check_login(self) -> Self:
        if bool(self.user) != bool(self.password.get_secret_value()):
            raise ValueError("SMTP_USER and SMTP_PASSWORD belong together")
        if self.user and self.security == SMTPSecurity.NONE:
            raise ValueError("SMTP_SECURITY=none would send the password in plain text")
        return self


class EmailProvider(StrEnum):
    SES = "ses"
    SMTP = "smtp"


class Settings(BaseSettings):
    """Application settings container. The settings of the email provider are read only when it is chosen."""

    log_level: str = "INFO"
    email_provider: EmailProvider = EmailProvider.SES
    rabbitmq: RabbitMQSettings = Field(default_factory=RabbitMQSettings)
    postgres: PostgresSettings = Field(default_factory=PostgresSettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
