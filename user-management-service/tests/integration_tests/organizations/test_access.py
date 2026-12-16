"""Platform Core changes the members in the copy, and this service must notice it on the next request."""

from uuid import uuid4

import pytest
from shared_models.feature_flags.flags import feature_enabled
from sqlalchemy import update
from src.infrastructure.postgres.schemas.organization import OrganizationMemberORM

from tests.integration_tests.test_db import engine

pytestmark = pytest.mark.asyncio

NEW_VACANCY = {"title": "", "job_description": "", "seniority": "", "language": ""}


@pytest.fixture(autouse=True)
def employer_feature_enabled(monkeypatch):
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "true")
    feature_enabled.cache_clear()
    yield
    feature_enabled.cache_clear()


async def _statuses(test_client, organization_id, account) -> tuple[int, int]:
    """Read the vacancies, and try to create one with an invalid body: 422 means that the role is sufficient."""
    url = f"/api/v1/organizations/{organization_id}/vacancies"
    listed = await test_client.get(url, headers=account.headers)
    created = await test_client.post(url, json=NEW_VACANCY, headers=account.headers)
    return listed.status_code, created.status_code


async def test_roles_of_the_copy_are_applied(test_client, create_account, create_organization):
    owner, recruiter, manager, former = [
        await create_account(name) for name in ("owner", "recruiter", "manager", "former")
    ]
    organization_id = await create_organization(
        owner,
        recruiter=(recruiter, "recruiter", "active"),
        manager=(manager, "hiring_manager", "active"),
        former=(former, "admin", "inactive"),
    )
    for account in (owner, recruiter):
        assert await _statuses(test_client, organization_id, account) == (200, 422)
    assert await _statuses(test_client, organization_id, manager) == (200, 403)
    assert await _statuses(test_client, organization_id, former) == (404, 404)


async def test_change_acts_on_the_same_token(test_client, create_account, create_organization):
    owner, recruiter = await create_account("owner"), await create_account("recruiter")
    organization_id = await create_organization(owner, recruiter=(recruiter, "recruiter", "active"))
    assert await _statuses(test_client, organization_id, recruiter) == (200, 422)
    async with engine.begin() as conn:
        await conn.execute(
            update(OrganizationMemberORM).where(OrganizationMemberORM.user_id == recruiter.id).values(status="inactive")
        )
    assert await _statuses(test_client, organization_id, recruiter) == (404, 404)


async def test_admin_of_one_organization_cannot_open_another(test_client, create_account, create_organization):
    admin_a, admin_b = await create_account("admin_a"), await create_account("admin_b")
    own, foreign = await create_organization(admin_a), await create_organization(admin_b)
    for organization_id in (foreign, uuid4()):
        assert await _statuses(test_client, organization_id, admin_a) == (404, 404)
    # A query parameter that names the actor's own organization must not satisfy the check of the path.
    response = await test_client.get(
        f"/api/v1/organizations/{foreign}/vacancies", params={"organization_id": str(own)}, headers=admin_a.headers
    )
    assert response.status_code == 404
