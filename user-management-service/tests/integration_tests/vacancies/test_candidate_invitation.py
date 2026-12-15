from datetime import datetime

import pytest
from shared_models.feature_flags.flags import feature_enabled
from src.config import settings

CANDIDATE_EMAIL = "candidate@example.com"


@pytest.fixture(autouse=True)
def employer_feature_enabled(monkeypatch):
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "true")
    monkeypatch.setattr(settings.assessment_settings, "invitation_token_pepper", "test-pepper")
    feature_enabled.cache_clear()
    yield
    feature_enabled.cache_clear()


@pytest.mark.asyncio
async def test_invitation_and_attempt_store_timezone_aware_times(test_client):
    user = {
        "email": "recruiter@example.com",
        "password": "Password1!",
        "username": "recruiter",
        "first_name": "Test",
        "second_name": "Recruiter",
        "phone_number": "+12025550123",
    }
    assert (await test_client.post("/api/v1/auth/signup", json=user)).status_code == 201
    login = {"username": user["username"], "password": user["password"]}
    token = (await test_client.post("/api/v1/auth/token", data=login)).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    organization = (await test_client.post("/api/v1/orgs", json={"name": "Example"}, headers=headers)).json()
    vacancies_url = f"/api/v1/organizations/{organization['org_id']}/vacancies"
    vacancy = {
        "title": "Backend Developer",
        "job_description": "Build services",
        "seniority": "middle",
        "language": "en",
        "template": {
            "mode": "technical",
            "question_count": 5,
            "duration_minutes": 30,
            "attempt_limit": 1,
            "criteria": [{"skill": "Python", "required": True, "weight": 100, "expected_level": "middle"}],
        },
    }
    created = await test_client.post(vacancies_url, json=vacancy, headers=headers)
    vacancy_url = f"{vacancies_url}/{created.json()['id']}"
    assert (await test_client.post(f"{vacancy_url}/activate", headers=headers)).status_code == 200

    invitation = await test_client.post(f"{vacancy_url}/invitations", json={"email": CANDIDATE_EMAIL}, headers=headers)

    assert invitation.status_code == 201, invitation.text
    assert datetime.fromisoformat(invitation.json()["expires_at"]).tzinfo is not None
    started = await test_client.post(
        f"/api/public/invitations/{invitation.json()['invitation_token']}/start",
        json={"email": CANDIDATE_EMAIL, "consent_version": "v1"},
    )
    assert started.status_code == 200, started.text
