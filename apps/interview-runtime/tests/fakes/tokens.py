from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE

from tests.conftest import PRIVATE_KEY


def mint_session_token(session_id: UUID, **overrides: object) -> str:
    claims: dict[str, object] = {
        "sub": str(session_id),
        "aud": INTERVIEW_SESSION_AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(minutes=10),
    }
    claims.update(overrides)
    return jwt.encode(claims, PRIVATE_KEY, algorithm="RS256")
