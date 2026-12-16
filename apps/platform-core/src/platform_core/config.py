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
        return URL.create(
            "postgresql+asyncpg",
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.name,
        )

    model_config = SettingsConfigDict(env_prefix="POSTGRES_", env_file=".env", extra="ignore")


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

    model_config = SettingsConfigDict(env_prefix="RABBITMQ_", env_file=".env", extra="ignore")


class ExtensionSettings(BaseSettings):
    """External packages that Core loads at the start. The migration job reads them too."""

    extensions: list[str] = Field(default_factory=list)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class Settings(ExtensionSettings):
    """Application settings container."""

    debug: bool = False
    log_level: str = "INFO"
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://localhost"])
    readiness_timeout_seconds: float = 2.0

    postgres: PostgresSettings = Field(default_factory=PostgresSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    rabbitmq: RabbitMQSettings = Field(default_factory=RabbitMQSettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
