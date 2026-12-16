from uuid import UUID

import pytest
from jwt_handler.handlers import JWTTokenHandler
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.identity.emails import AccountEmails
from platform_core.identity.public import IRegistrationStep
from platform_core.identity.registration.register_user import RegisterUser
from platform_core.identity.tokens import TokenService
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration_tests.identity.conftest import Identity, profile

SIGN_UP = "/api/v1/auth/signup"


async def test_signup_returns_the_profile_and_stores_the_email_with_the_user(identity: Identity) -> None:
    response = await identity.client.post(SIGN_UP, json=profile())
    assert response.status_code == 201
    body = response.json()
    expected = {
        "first_name": "Robin",
        "second_name": "Иванова",
        "username": "robin",
        "email": "robin@example.com",
        "role": "USER",
        "is_blocked": False,
        "is_email_verified": False,
        "subscription_tier": "free",
    }
    assert body.items() >= expected.items()
    assert "password" not in response.text
    [email] = await identity.emails()
    assert (email["to"], email["template"], email["category"]) == (
        "robin@example.com",
        "email_verification",
        "security",
    )


@pytest.mark.parametrize("repeated", ["username", "email", "phone_number"])
async def test_repeated_value_is_rejected_without_an_email(identity: Identity, repeated: str) -> None:
    first, second = profile("robin"), profile("sparrow")
    assert (await identity.client.post(SIGN_UP, json=first)).status_code == 201
    response = await identity.client.post(SIGN_UP, json={**second, repeated: first[repeated]})
    assert response.status_code == 400
    assert response.json()["detail"] == "Unique constraint violation"
    assert len(await identity.emails()) == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "not-an-email"),
        ("phone_number", "not-a-phone"),
        ("username", "_robin"),
        ("first_name", "R1"),
        ("password", "no-digits-here"),
        ("password", "a" * 72 + "1"),
        ("password", "я" * 36 + "1"),
    ],
)
async def test_wrong_value_is_rejected_and_not_repeated(identity: Identity, field: str, value: str) -> None:
    response = await identity.client.post(SIGN_UP, json={**profile(), field: value})
    assert response.status_code == 422
    assert field in response.json()["detail"]
    assert value not in response.text


class FailingStep(IRegistrationStep):
    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        # The account is visible inside the transaction, so a foreign key to it would work.
        found = await uow.session.scalar(text("SELECT count(*) FROM users WHERE id = :id"), {"id": user_id})
        raise RuntimeError(f"found {found}")


async def test_failed_step_of_another_module_creates_no_account(
    identity: Identity,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    token_handler: JWTTokenHandler,
) -> None:
    emails = AccountEmails(TokenService(token_handler), settings.frontend, settings.rabbitmq)
    register_user = RegisterUser(lambda: IdentityUnitOfWork(session_factory), emails, [FailingStep()])
    with pytest.raises(RuntimeError, match="found 1"):
        await register_user(**profile())
    assert await identity.query("SELECT id FROM users") == []
    assert await identity.emails() == []
