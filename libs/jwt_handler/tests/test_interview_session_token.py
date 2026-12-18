from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt_handler.exceptions import ExpiredSignatureError, InvalidTokenError
from jwt_handler.handlers import InterviewSessionTokenIssuer, InterviewSessionTokenVerifier, JWTTokenHandler

AUDIENCE = "interview-session"
SESSION_ID = uuid4()
EXPIRES_AT = (datetime.now(UTC) + timedelta(minutes=10)).replace(microsecond=0)


def create_keys() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_key = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public_key = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private_key.decode(), public_key.decode()


PRIVATE_KEY, PUBLIC_KEY = create_keys()


def test_issued_token_is_accepted_and_holds_nothing_else() -> None:
    token = InterviewSessionTokenIssuer(PRIVATE_KEY, AUDIENCE).issue(SESSION_ID, EXPIRES_AT)

    assert InterviewSessionTokenVerifier(PUBLIC_KEY, AUDIENCE).verify(token) == SESSION_ID
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims == {"sub": str(SESSION_ID), "aud": AUDIENCE, "exp": int(EXPIRES_AT.timestamp())}


def test_expired_token_is_rejected() -> None:
    token = InterviewSessionTokenIssuer(PRIVATE_KEY, AUDIENCE).issue(SESSION_ID, datetime.now(UTC) - timedelta(1))

    with pytest.raises(ExpiredSignatureError):
        InterviewSessionTokenVerifier(PUBLIC_KEY, AUDIENCE).verify(token)


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "candidate-interview"},
        {"aud": [AUDIENCE, "candidate-interview"]},
        {"aud": None},
        {"exp": None},
        {"sub": None},
        {"sub": "session-1"},
    ],
)
def test_token_with_wrong_claims_is_rejected(changes: dict[str, object]) -> None:
    claims = {"sub": str(SESSION_ID), "aud": AUDIENCE, "exp": EXPIRES_AT, **changes}
    token = jwt.encode({name: value for name, value in claims.items() if value is not None}, PRIVATE_KEY, "RS256")

    with pytest.raises(InvalidTokenError):
        InterviewSessionTokenVerifier(PUBLIC_KEY, AUDIENCE).verify(token)


def test_token_with_another_signature_is_rejected() -> None:
    token = InterviewSessionTokenIssuer(create_keys()[0], AUDIENCE).issue(SESSION_ID, EXPIRES_AT)

    with pytest.raises(InvalidTokenError):
        InterviewSessionTokenVerifier(PUBLIC_KEY, AUDIENCE).verify(token)


def test_session_token_is_not_an_access_token() -> None:
    token = InterviewSessionTokenIssuer(PRIVATE_KEY, AUDIENCE).issue(SESSION_ID, EXPIRES_AT)

    with pytest.raises(InvalidTokenError):
        JWTTokenHandler(public_key=PUBLIC_KEY, private_key="").decode_jwt(token)
