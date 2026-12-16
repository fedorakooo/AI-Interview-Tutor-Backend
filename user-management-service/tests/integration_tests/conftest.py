from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jwt_handler.generators import AccessTokenGenerator
from sqlalchemy import insert, update
from src.api.dependencies.auth import get_token_handler
from src.domain.value_objects.user_role import UserRole
from src.infrastructure.postgres.schemas.organization import OrganizationMemberORM, OrganizationORM
from src.infrastructure.postgres.schemas.user import UserORM
from src.main import app

from tests.conftest import faker
from tests.integration_tests.test_db import drop_db, engine, init_db


@dataclass(frozen=True)
class Account:
    """An account with a token, as Platform Core creates them."""

    id: UUID
    email: str
    headers: dict[str, str] = field(repr=False)

    async def update(self, **values: Any) -> None:
        async with engine.begin() as conn:
            await conn.execute(update(UserORM).where(UserORM.id == self.id).values(**values))


CreateAccount = Callable[..., Awaitable[Account]]
CreateOrganization = Callable[..., Awaitable[UUID]]


@pytest_asyncio.fixture(autouse=True)
async def setup_database():
    try:
        await init_db()
        yield
    finally:
        await drop_db()


@pytest_asyncio.fixture
async def test_client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost") as client:
        yield client


@pytest.fixture
def create_account() -> CreateAccount:
    async def create(username: str = "recruiter") -> Account:
        user_id, email = uuid4(), f"{username}@example.com"
        async with engine.begin() as conn:
            await conn.execute(
                insert(UserORM).values(
                    id=user_id,
                    first_name="Test",
                    second_name="Member",
                    username=username,
                    hashed_password="not-used-here",
                    phone_number=faker.unique.numerify("+1##########"),
                    email=email,
                    role=UserRole.USER,
                )
            )
        token = AccessTokenGenerator(get_token_handler()).generate_access_token(
            user_id=str(user_id), username=username, user_role=UserRole.USER, is_blocked=False
        )
        return Account(user_id, email, {"Authorization": f"Bearer {token}"})

    return create


@pytest.fixture
def create_organization() -> CreateOrganization:
    """Store an organization and its members, as Platform Core copies them."""

    async def create(owner: Account, **roles: tuple[Account, str, str]) -> UUID:
        organization_id = uuid4()
        members = [(owner, "admin", "active"), *roles.values()]
        async with engine.begin() as conn:
            await conn.execute(
                insert(OrganizationORM).values(id=organization_id, name="Example", owner_user_id=owner.id)
            )
            await conn.execute(
                insert(OrganizationMemberORM),
                [
                    {"organization_id": organization_id, "user_id": account.id, "role": role, "status": status}
                    for account, role, status in members
                ],
            )
        return organization_id

    return create
