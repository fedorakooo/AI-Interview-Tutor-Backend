from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from api_client import ApiClient
from scenario import TEMPLATE
from test_employer_flow import create_active_vacancy

from load.config import LoadConfig

FOCUS_WEIGHTS = (17, 17, 17, 17, 16, 16)
# The template must not end an interview by time before the planned questions are asked.
SPARE_MINUTES = 30


@dataclass(frozen=True)
class Attempt:
    id: str
    issue_interview_token: Callable[[], str]


def build_template(config: LoadConfig) -> dict[str, Any]:
    """Build a template whose only limit is the number of questions: the focus areas need 30 answers to be covered."""
    criteria = [
        {
            "id": f"focus-{number}",
            "skill": f"Skill {number}",
            "required": number == 1,
            "weight": weight,
            "expected_level": "middle",
            "must_cover": ["Trade-offs"],
            "min_evidence": 5,
            "max_questions": 10,
        }
        for number, weight in enumerate(FOCUS_WEIGHTS, start=1)
    ]
    return {
        **TEMPLATE,
        "question_count": config.question_count,
        "duration_minutes": config.duration_seconds // 60 + SPARE_MINUTES,
        "cv_policy": "none",
        "brief": "Load test",
        "red_flags": [],
        "criteria": criteria,
        "custom_questions": [],
    }


def create_attempts(api: ApiClient, config: LoadConfig) -> list[Attempt]:
    """Create one vacancy through the old employer path and one candidate attempt for every session."""
    vacancy = create_active_vacancy(api)
    api.call("PUT", f"{vacancy.url}/template", token=vacancy.token, json=build_template(config))
    return [_start_attempt(api, vacancy.url, vacancy.token, number) for number in range(1, config.sessions + 1)]


def _start_attempt(api: ApiClient, vacancy_url: str, employer_token: str, number: int) -> Attempt:
    email = f"load-{number}@example.com"
    invitation = api.call("POST", f"{vacancy_url}/invitations", expect=201, token=employer_token, json={"email": email})
    started = api.call(
        "POST",
        f"/api/public/invitations/{invitation['invitation_token']}/start",
        json={"email": email, "consent_version": "load-1"},
    )
    # A template without a CV makes the attempt ready at once.
    assert started["status"] == "ready", started["status"]
    attempt_id, attempt_token = started["attempt_id"], started["attempt_token"]

    def issue_interview_token() -> str:
        url = f"/api/public/attempts/{attempt_id}/interview-token"
        return api.call("POST", url, token=attempt_token)["interview_token"]

    return Attempt(attempt_id, issue_interview_token)
