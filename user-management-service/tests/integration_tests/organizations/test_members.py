from dataclasses import dataclass
from uuid import UUID

import pytest
import pytest_asyncio
from shared_models.feature_flags.flags import feature_enabled
from sqlalchemy import select
from src.infrastructure.postgres.schemas.organization import OrganizationMemberORM

from tests.conftest import faker
from tests.integration_tests.test_db import engine


@dataclass(frozen=True)
class Account:
    id: UUID
    email: str
    headers: dict[str, str]


@pytest.fixture(autouse=True)
def employer_feature_enabled(monkeypatch):
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "true")
    feature_enabled.cache_clear()
    yield
    feature_enabled.cache_clear()


@pytest_asyncio.fixture
async def create_account(test_client):
    async def _create(username: str) -> Account:
        user_data = {
            "email": f"{username}@example.com",
            "password": "Password1!",
            "username": username,
            "first_name": "Test",
            "second_name": "Member",
            "phone_number": faker.phone_number(),
        }
        signup_response = await test_client.post("/api/v1/auth/signup", json=user_data)
        assert signup_response.status_code == 201, signup_response.text
        token_response = await test_client.post(
            "/api/v1/auth/token", data={"username": username, "password": user_data["password"]}
        )
        assert token_response.status_code == 200
        return Account(
            id=UUID(signup_response.json()["id"]),
            email=user_data["email"],
            headers={"Authorization": f"Bearer {token_response.json()['access_token']}"},
        )

    return _create


async def _create_org(test_client, owner: Account, name: str) -> UUID:
    response = await test_client.post("/api/v1/orgs", json={"name": name}, headers=owner.headers)
    assert response.status_code == 201
    return UUID(response.json()["org_id"])


async def _add_member(test_client, org_id: UUID, admin: Account, member: Account, role: str) -> None:
    response = await test_client.post(
        f"/api/v1/orgs/{org_id}/members", json={"email": member.email, "role": role}, headers=admin.headers
    )
    assert response.status_code == 201, response.text


async def _membership(org_id: UUID, user_id: UUID) -> tuple[str, str] | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                select(OrganizationMemberORM.role, OrganizationMemberORM.status).where(
                    OrganizationMemberORM.organization_id == org_id, OrganizationMemberORM.user_id == user_id
                )
            )
        ).one_or_none()
    return (row.role, row.status) if row else None


async def _attempt_all_changes(
    test_client, org_id: UUID, actor: Account, target: Account, newcomer: Account, params: dict[str, str] | None = None
) -> list[int]:
    """Try to add, change and deactivate a member; return the three status codes."""
    members_url = f"/api/v1/orgs/{org_id}/members"
    request = {"headers": actor.headers, "params": params}
    responses = [
        await test_client.post(members_url, json={"email": newcomer.email, "role": "admin"}, **request),
        await test_client.patch(f"{members_url}/{target.id}", json={"role": "admin"}, **request),
        await test_client.delete(f"{members_url}/{target.id}", **request),
    ]
    return [response.status_code for response in responses]


@pytest.mark.asyncio
async def test_org_admin_adds_changes_and_deactivates_member(test_client, create_account):
    admin, member = await create_account("org_admin"), await create_account("org_member")
    org_id = await _create_org(test_client, admin, "Org A")
    members_url = f"/api/v1/orgs/{org_id}/members"

    response = await test_client.post(
        members_url, json={"email": member.email, "role": "recruiter"}, headers=admin.headers
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"user_id": str(member.id), "role": "recruiter"}
    assert await _membership(org_id, member.id) == ("recruiter", "active")

    response = await test_client.patch(
        f"{members_url}/{member.id}", json={"role": "hiring_manager"}, headers=admin.headers
    )
    assert response.status_code == 200, response.text
    assert await _membership(org_id, member.id) == ("hiring_manager", "active")

    response = await test_client.delete(f"{members_url}/{member.id}", headers=admin.headers)
    assert response.status_code == 200, response.text
    assert await _membership(org_id, member.id) == ("hiring_manager", "inactive")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["recruiter", "hiring_manager"])
async def test_member_without_admin_role_gets_403(test_client, create_account, role):
    admin, member, newcomer = [await create_account(name) for name in ("org_admin", "org_member", "newcomer")]
    org_id = await _create_org(test_client, admin, "Org A")
    await _add_member(test_client, org_id, admin, member, role)

    assert await _attempt_all_changes(test_client, org_id, member, admin, newcomer) == [403, 403, 403]

    assert await _membership(org_id, admin.id) == ("admin", "active")
    assert await _membership(org_id, newcomer.id) is None


@pytest.mark.asyncio
async def test_outsider_gets_404(test_client, create_account):
    admin, outsider, newcomer = [await create_account(name) for name in ("org_admin", "outsider", "newcomer")]
    org_id = await _create_org(test_client, admin, "Org A")

    assert await _attempt_all_changes(test_client, org_id, outsider, admin, newcomer) == [404, 404, 404]

    assert await _membership(org_id, admin.id) == ("admin", "active")
    assert await _membership(org_id, newcomer.id) is None


@pytest.mark.asyncio
async def test_deactivated_admin_gets_404(test_client, create_account):
    admin, former_admin, newcomer = [await create_account(name) for name in ("org_admin", "former_admin", "newcomer")]
    org_id = await _create_org(test_client, admin, "Org A")
    await _add_member(test_client, org_id, admin, former_admin, "admin")
    response = await test_client.delete(f"/api/v1/orgs/{org_id}/members/{former_admin.id}", headers=admin.headers)
    assert response.status_code == 200

    assert await _attempt_all_changes(test_client, org_id, former_admin, admin, newcomer) == [404, 404, 404]

    assert await _membership(org_id, admin.id) == ("admin", "active")
    assert await _membership(org_id, newcomer.id) is None


@pytest.mark.asyncio
async def test_admin_of_one_org_cannot_modify_member_of_another(test_client, create_account):
    admin_a, admin_b, member_b, newcomer = [
        await create_account(name) for name in ("admin_a", "admin_b", "member_b", "newcomer")
    ]
    org_a = await _create_org(test_client, admin_a, "Org A")
    org_b = await _create_org(test_client, admin_b, "Org B")
    await _add_member(test_client, org_b, admin_b, member_b, "recruiter")

    assert await _attempt_all_changes(test_client, org_b, admin_a, member_b, newcomer) == [404, 404, 404]
    # A query parameter naming the actor's own organization must not satisfy the role check for the path one.
    spoofed = {"organization_id": str(org_a)}
    assert await _attempt_all_changes(test_client, org_b, admin_a, member_b, newcomer, spoofed) == [404, 404, 404]
    # Organization B members are not reachable through organization A's URLs either.
    url = f"/api/v1/orgs/{org_a}/members/{member_b.id}"
    assert (await test_client.patch(url, json={"role": "admin"}, headers=admin_a.headers)).status_code == 404
    assert (await test_client.delete(url, headers=admin_a.headers)).status_code == 404

    assert await _membership(org_b, member_b.id) == ("recruiter", "active")
    assert await _membership(org_b, newcomer.id) is None
    assert await _membership(org_a, member_b.id) is None
