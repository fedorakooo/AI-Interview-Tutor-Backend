import pytest
from shared_models.feature_flags.flags import feature_enabled

TEMPLATE = {
    "mode": "technical",
    "question_count": 5,
    "duration_minutes": 30,
    "attempt_limit": 1,
    "criteria": [{"skill": "Python", "required": True, "weight": 100, "expected_level": "middle"}],
}


@pytest.fixture(autouse=True)
def employer_feature_enabled(monkeypatch):
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "true")
    feature_enabled.cache_clear()
    yield
    feature_enabled.cache_clear()


@pytest.mark.asyncio
async def test_create_vacancy_stores_vacancy_before_its_template(test_client):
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
    url = f"/api/v1/organizations/{organization['org_id']}/vacancies"
    body = {
        "title": "Backend Developer",
        "job_description": "Build services",
        "seniority": "middle",
        "language": "en",
        "template": TEMPLATE,
    }

    response = await test_client.post(url, json=body, headers=headers)

    assert response.status_code == 201, response.text
    activated = await test_client.post(f"{url}/{response.json()['id']}/activate", headers=headers)
    assert activated.json()["active_template_version"] == 1
