from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from api_client import ApiClient
from platform_admin import give_team_plan, sign_up_platform_admin
from test_workspaces import create_organization

from load.config import TEMPLATE_MINUTES, LoadConfig

TOPIC_WEIGHTS = (17, 17, 17, 17, 16, 16)


@dataclass(frozen=True)
class Interview:
    """The way of one person through the API of Platform Core."""

    create: Callable[[], str]
    issue_token: Callable[[], str]
    # Whether the report is ready and what the workspace has used: interviews and reservations.
    read_result: Callable[[], tuple[bool, tuple[int, int]]]


def build_template(config: LoadConfig) -> dict[str, Any]:
    """Build a template whose only limit is the number of questions: the topics need 30 answers to be covered."""
    topics = [
        {
            "id": f"topic-{number}",
            "skill": f"Skill {number}",
            "required": number == 1,
            "weight": weight,
            "must_cover": ["Trade-offs"],
            "min_evidence": 5,
            "max_questions": 10,
        }
        for number, weight in enumerate(TOPIC_WEIGHTS, start=1)
    ]
    return {
        "level": "middle",
        "language": "en",
        "duration_minutes": TEMPLATE_MINUTES,
        "mode": "technical",
        "question_count": config.question_count,
        "topics": topics,
        "cv_policy": "none",
    }


def prepare_interviews(api: ApiClient, config: LoadConfig) -> list[Interview]:
    """Prepare a person, a plan and a template for every session, because a person can have only one open interview."""
    admin_token = sign_up_platform_admin(api)
    return [_prepare_interview(api, admin_token, config, number) for number in range(1, config.sessions + 1)]


def _prepare_interview(api: ApiClient, admin_token: str, config: LoadConfig, number: int) -> Interview:
    """Only an organization has own templates, and a system template asks too few questions for a long run."""
    user, token = api.sign_up_verified()
    workspace_id = create_organization(api, token, f"Load {number}")
    give_team_plan(api, admin_token, workspace_id, seats=1)
    workspace = f"/api/v1/workspaces/{workspace_id}"
    api.call("PATCH", workspace, token=token, json={"personal_features_enabled": True})

    content = {"title": "Load test", "template": build_template(config)}
    template = api.call("POST", f"{workspace}/training-templates", expect=201, token=token, json=content)
    version = api.call("POST", f"{workspace}/training-templates/{template['id']}/versions", expect=201, token=token)
    session_id, access_token = "", token

    def create() -> str:
        nonlocal session_id
        session = api.call(
            "POST",
            f"{workspace}/interview-sessions",
            expect=201,
            token=token,
            headers={"Idempotency-Key": str(uuid4())},
            json={"template_version_id": version["id"]},
        )
        session_id = session["id"]
        return session_id

    def issue_token() -> str:
        nonlocal access_token
        # The access token of the account ends before a long interview does.
        access_token = api.log_in(user["username"])["access_token"]
        url = f"{workspace}/interview-sessions/{session_id}/connection-token"
        return api.call("POST", url, token=access_token)["token"]

    def read_result() -> tuple[bool, tuple[int, int]]:
        report = api.call("GET", f"{workspace}/interview-sessions/{session_id}", token=access_token)["report"]
        usage = api.call("GET", f"{workspace}/billing/entitlements", token=access_token)["usage"]
        is_ready = report is not None and report["status"] == "ready"
        return is_ready, (usage["interviews_used"], usage["interviews_reserved"])

    return Interview(create, issue_token, read_result)
