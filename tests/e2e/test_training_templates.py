"""Core loads the system templates after its start, and an organization publishes its own ones."""

from typing import Any

from api_client import ApiClient, wait_until
from test_workspaces import create_organization


def test_catalogue_and_templates_of_an_organization(api: ApiClient) -> None:
    (_, token), (_, stranger_token) = api.sign_up_verified(), api.sign_up_verified()
    workspace = f"/api/v1/workspaces/{create_organization(api, token, 'Templates')}"

    def catalogue() -> list[dict[str, Any]]:
        return api.call("GET", f"{workspace}/training-catalogue", token=token)

    wait_until(catalogue, description="the system templates", timeout=30)
    kinds = [item["kind"] for item in catalogue()]
    assert min(kinds.count("speciality"), kinds.count("technology")) >= 3

    content = {
        "title": "Queries",
        "template": {
            "level": "junior",
            "language": "en",
            "duration_minutes": 15,
            "mode": "technical",
            "question_count": 5,
            "topics": [{"id": "sql", "skill": "SQL", "required": True, "weight": 100}],
        },
    }
    created = api.call("POST", f"{workspace}/training-templates", expect=201, token=token, json=content)
    template = f"{workspace}/training-templates/{created['id']}"
    version = api.call("POST", f"{template}/versions", expect=201, token=token)
    found = api.call("GET", template, token=token)
    assert (found["status"], found["version_id"]) == ("published", version["id"])
    api.call("GET", template, token=stranger_token, expect=404)
