import os

import pytest

from platform_core.config import Settings

DEFAULTS = {
    "POSTGRES_HOST": "localhost",
    "POSTGRES_USER": "postgres",
    "POSTGRES_PASSWORD": "postgres",
    "POSTGRES_NAME": "platform_core_test",
    "REDIS_HOST": "localhost",
    "REDIS_USER": "default",
    "REDIS_PASSWORD": "",
    "RABBITMQ_HOST": "localhost",
    "RABBITMQ_USER": "guest",
    "RABBITMQ_PASSWORD": "guest",
}
for name, value in DEFAULTS.items():
    os.environ.setdefault(name, value)


@pytest.fixture
def settings() -> Settings:
    return Settings()
