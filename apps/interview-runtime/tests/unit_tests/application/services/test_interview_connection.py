from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from jwt_handler.handlers import InterviewSessionTokenIssuer
from jwt_handler.value_objects import CANDIDATE_INTERVIEW_AUDIENCE, TokenType, candidate_interview_scope
from shared_models.feature_flags.flags import feature_enabled
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE
from src.config import settings
from src.domain.enums.cv_policy import CvPolicy
from src.domain.exceptions.interview_context_errors import (
    InterviewContextNotFoundError,
    InterviewContextUnavailableError,
    InterviewNotReadyError,
)
from src.domain.exceptions.session_token_error import InvalidSessionTokenError

from tests.conftest import PRIVATE_KEY, PUBLIC_KEY
from tests.fakes.builders import build_context
from tests.fakes.stack import FakeStack
from tests.fakes.tokens import mint_core_token, mint_interview_token

TOKENS: dict[str, Callable[..., str]] = {
    "personal": mint_core_token,
    "corporate": mint_core_token,
    "legacy": mint_interview_token,
}
KINDS = list(TOKENS)


@pytest.fixture(autouse=True)
def enabled_flag(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "true")
    monkeypatch.setattr(settings.jwt_settings, "public_key", PUBLIC_KEY)
    feature_enabled.cache_clear()
    yield
    feature_enabled.cache_clear()


def build_stack(kind: str = "legacy", error: Exception | None = None, policy: CvPolicy = CvPolicy.NONE) -> FakeStack:
    return FakeStack(context=build_context(policy, kind), context_error=error)


def requested(stack: FakeStack) -> tuple[list[UUID], list[UUID]]:
    return stack.context_client.requested, stack.other_context_client.requested


@pytest.mark.parametrize("kind", KINDS)
async def test_token_type_selects_the_source_and_gives_the_session_id(kind: str) -> None:
    stack = build_stack(kind)
    session_id = stack.context.session_id

    connection = await stack.container.interview_session_service.open_connection(TOKENS[kind](session_id))

    assert (connection.session_id, connection.context) == (session_id, stack.context)
    assert requested(stack) == ([session_id], [])


async def test_token_that_core_signs_opens_the_session() -> None:
    stack = build_stack("personal")
    session_id = stack.context.session_id
    # Core signs its tokens with the same class and the same audience.
    issuer = InterviewSessionTokenIssuer(PRIVATE_KEY, INTERVIEW_SESSION_AUDIENCE)
    token = issuer.issue(session_id, datetime.now(UTC) + timedelta(minutes=10))

    connection = await stack.container.interview_session_service.open_connection(token)

    assert connection.session_id == session_id


@pytest.mark.parametrize(("kind", "token_kind"), [("legacy", "personal"), ("personal", "legacy")])
async def test_token_of_one_type_never_reaches_the_source_of_the_other(kind: str, token_kind: str) -> None:
    stack = build_stack(kind)

    with pytest.raises(InterviewContextNotFoundError):
        await stack.container.interview_session_service.open_connection(TOKENS[token_kind](stack.context.session_id))

    # The source of the token does not know the session, and the source that knows it is not asked.
    assert requested(stack) == ([], [stack.context.session_id])


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("token", ["not-a-jwt", ""])
async def test_garbage_token_is_rejected_without_calling_a_source(kind: str, token: str) -> None:
    stack = build_stack(kind)

    with pytest.raises(InvalidSessionTokenError):
        await stack.container.interview_session_service.open_connection(token)

    assert requested(stack) == ([], [])


@pytest.mark.parametrize(
    ("kind", "claims"),
    [
        ("legacy", {"type": TokenType.ACCESS}),
        ("legacy", {"sub": "attempt-1", "scope": candidate_interview_scope("attempt-1")}),
        ("legacy", {"aud": "another-service"}),
        ("personal", {"sub": "session-1"}),
        ("personal", {"aud": "another-service"}),
        ("personal", {"aud": [INTERVIEW_SESSION_AUDIENCE, CANDIDATE_INTERVIEW_AUDIENCE]}),
        ("personal", {"exp": datetime.now(UTC) - timedelta(minutes=1)}),
    ],
)
async def test_token_with_wrong_claims_is_rejected(kind: str, claims: dict[str, object]) -> None:
    stack = build_stack(kind)

    with pytest.raises(InvalidSessionTokenError):
        await stack.container.interview_session_service.open_connection(TOKENS[kind](uuid4(), **claims))

    assert requested(stack) == ([], [])


@pytest.mark.parametrize("kind", KINDS)
async def test_context_for_another_session_is_rejected(kind: str) -> None:
    with pytest.raises(InterviewContextUnavailableError):
        await build_stack(kind).container.interview_session_service.open_connection(TOKENS[kind](uuid4()))


@pytest.mark.parametrize("kind", KINDS)
async def test_context_errors_propagate(kind: str) -> None:
    stack = build_stack(kind, InterviewNotReadyError())

    with pytest.raises(InterviewNotReadyError):
        await stack.container.interview_session_service.open_connection(TOKENS[kind](stack.context.session_id))


@pytest.mark.parametrize("kind", KINDS)
async def test_reconnect_keeps_the_context_that_the_session_started_with(kind: str) -> None:
    stack = build_stack(kind)
    service = stack.container.interview_session_service
    token = TOKENS[kind](stack.context.session_id)
    connection = await service.register_connection(await service.open_connection(token))
    assert [output async for output in service.open_session(connection, None)]
    template = replace(stack.context.template, question_count=stack.context.template.question_count + 1)
    stack.context_client.context = replace(stack.context, template=template, template_version=99)

    reconnected = await service.open_connection(token)

    assert reconnected.context == stack.context
    assert reconnected.question_count == stack.context.template.question_count
