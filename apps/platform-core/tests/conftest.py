import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from platform_core.config import Settings

DEFAULTS = {
    "POSTGRES_HOST": "localhost",
    "POSTGRES_USER": "postgres",
    "POSTGRES_PASSWORD": "postgres",
    "POSTGRES_NAME": "platform_core_test",
    "POSTGRES_SERVICE_USER": "postgres",
    "POSTGRES_SERVICE_PASSWORD": "postgres",
    "REDIS_HOST": "localhost",
    "REDIS_USER": "default",
    "REDIS_PASSWORD": "",
    "RABBITMQ_HOST": "localhost",
    "RABBITMQ_USER": "guest",
    "RABBITMQ_PASSWORD": "guest",
    "S3_ENDPOINT_URL": "http://localhost:4566",
    "S3_ACCESS_KEY": "test",
    "S3_SECRET_ACCESS_KEY": "test",
}
for name, value in DEFAULTS.items():
    os.environ.setdefault(name, value)


def create_key_pair() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_key = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public_key = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return public_key.decode(), private_key.decode()


# Every run signs its tokens with a new key.
os.environ["PUBLIC_KEY"], os.environ["PRIVATE_KEY"] = create_key_pair()


@pytest.fixture
def settings() -> Settings:
    return Settings()
