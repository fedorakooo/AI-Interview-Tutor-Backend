from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from jwt_handler.handlers import InterviewSessionTokenIssuer
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE
from src.config import settings
from src.domain.enums.cv_policy import CvPolicy
from src.domain.exceptions.interview_context_errors import (
    InterviewContextUnavailableError,
    InterviewNotReadyError,
)
from src.domain.exceptions.session_token_error import InvalidSessionTokenError

from tests.conftest import PRIVATE_KEY, PUBLIC_KEY
from tests.fakes.builders import build_context
from tests.fakes.stack import FakeStack
from tests.fakes.tokens import mint_session_token

KINDS = ["personal", "corporate"]


@pytest.fixture(autouse=True)
def public_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.jwt_settings, "public_key", PUBLIC_KEY)


def build_stack(kind: str = "personal", error: Exception | None = None, policy: CvPolicy = CvPolicy.NONE) -> FakeStack:
    return FakeStack(context=build_context(policy, kind), context_error=error)


@pytest.mark.parametrize("kind", KINDS)
async def test_token_gives_the_session_id(kind: str) -> None:
    stack = build_stack(kind)
    session_id = stack.context.session_id

    connection = await stack.container.interview_session_service.open_connection(mint_session_token(session_id))

    assert (connection.session_id, connection.context) == (session_id, stack.context)
    assert stack.context_client.requested == [session_id]


async def test_token_that_core_signs_opens_the_session() -> None:
    stack = build_stack("personal")
    session_id = stack.context.session_id
    # Core signs its tokens with the same class and the same audience.
    issuer = InterviewSessionTokenIssuer(PRIVATE_KEY, INTERVIEW_SESSION_AUDIENCE)
    token = issuer.issue(session_id, datetime.now(UTC) + timedelta(minutes=10))

    connection = await stack.container.interview_session_service.open_connection(token)

    assert connection.session_id == session_id


@pytest.mark.parametrize("token", ["not-a-jwt", ""])
async def test_garbage_token_is_rejected_without_calling_core(token: str) -> None:
    stack = build_stack()

    with pytest.raises(InvalidSessionTokenError):
        await stack.container.interview_session_service.open_connection(token)

    assert stack.context_client.requested == []


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "session-1"},
        {"aud": "another-service"},
        {"aud": [INTERVIEW_SESSION_AUDIENCE, "another-service"]},
        {"exp": datetime.now(UTC) - timedelta(minutes=1)},
    ],
)
async def test_token_with_wrong_claims_is_rejected(claims: dict[str, object]) -> None:
    stack = build_stack()

    with pytest.raises(InvalidSessionTokenError):
        await stack.container.interview_session_service.open_connection(mint_session_token(uuid4(), **claims))

    assert stack.context_client.requested == []


@pytest.mark.parametrize("kind", KINDS)
async def test_context_for_another_session_is_rejected(kind: str) -> None:
    with pytest.raises(InterviewContextUnavailableError):
        await build_stack(kind).container.interview_session_service.open_connection(mint_session_token(uuid4()))


@pytest.mark.parametrize("kind", KINDS)
async def test_context_errors_propagate(kind: str) -> None:
    stack = build_stack(kind, InterviewNotReadyError())

    with pytest.raises(InterviewNotReadyError):
        await stack.container.interview_session_service.open_connection(mint_session_token(stack.context.session_id))


@pytest.mark.parametrize("kind", KINDS)
async def test_reconnect_keeps_the_context_that_the_session_started_with(kind: str) -> None:
    stack = build_stack(kind)
    service = stack.container.interview_session_service
    token = mint_session_token(stack.context.session_id)
    connection = await service.register_connection(await service.open_connection(token))
    assert [output async for output in service.open_session(connection, None)]
    template = replace(stack.context.template, question_count=stack.context.template.question_count + 1)
    stack.context_client.context = replace(stack.context, template=template, template_version=99)

    reconnected = await service.open_connection(token)

    assert reconnected.context == stack.context
    assert reconnected.question_count == stack.context.template.question_count
