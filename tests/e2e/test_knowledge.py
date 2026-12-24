"""The reports of the interviews become the knowledge profile, and its gaps become an adaptive interview."""

from typing import Any
from uuid import uuid4

from api_client import ApiClient, wait_until
from interview_client import InterviewClient
from scenario import RUSSIAN_QUESTION
from test_interview_lifecycle import INTRO_ANSWER, start_own_interview

PROFILE_TIMEOUT_SECONDS = 90
# An adaptive interview needs two interviews and three checked skills.
SKIPPED_QUESTIONS = 4


def finish_interview(api: ApiClient, email: str, token: str) -> tuple[str, str]:
    """Skip several questions, so their topics become weak, and return the ids of the workspace and the interview."""
    interview = start_own_interview(api, email, token)
    with InterviewClient(interview.token) as client:
        client.read_messages(1)
        client.send_answer(INTRO_ANSWER)
        client.read_messages(1)
        for _ in range(SKIPPED_QUESTIONS):
            client.send_skip(str(uuid4()))
            client.read_messages(1)
        client.send_end()
        client.read_session_completed()
    return interview.workspace_id, interview.session_id


def test_interviews_fill_the_profile_and_its_gaps_start_an_adaptive_one(api: ApiClient) -> None:
    user, token = api.sign_up_verified()
    sessions: list[str] = []
    path = ""

    def skills() -> list[dict[str, Any]]:
        return api.call("GET", f"{path}/knowledge-profile", token=token)["skills"]

    def checked_sessions() -> set[str]:
        return {item["session_id"] for skill in skills() for item in skill["evidence"]}

    level = {"level": "junior", "language": "ru"}
    for _ in range(2):
        workspace_id, session_id = finish_interview(api, user["email"], token)
        path = f"/api/v1/workspaces/{workspace_id}"
        sessions.append(session_id)
        wait_until(
            lambda: checked_sessions() == set(sessions),
            description="the interview in the profile",
            timeout=PROFILE_TIMEOUT_SECONDS,
        )
        if len(sessions) == 1:
            refused = api.call("POST", f"{path}/adaptive-interview", expect=409, token=token, json=level)
            assert (refused["code"], refused["reason"]) == ("ADAPTIVE_INTERVIEW_UNAVAILABLE", "not_enough_data")

    weak = [item for item in skills() if item["gap"] == "weak"]
    assert len(weak) >= 3
    assert all((item["level"], item["score"]) == ("weak", 0) for item in weak)
    assert all({proof["source"] for proof in item["evidence"]} == {"system_template"} for item in weak)

    proposal = api.call("GET", f"{path}/adaptive-interview", token=token)
    assert proposal["is_available"] and proposal["topics"][0]["reason"] == "weak"
    created = api.call("POST", f"{path}/adaptive-interview", expect=201, token=token, json=level)
    draft, reasons = created["draft"], created["reasons"]
    assert [item["skill_key"] for item in reasons] == [item["skill_key"] for item in proposal["topics"]]
    assert reasons[0]["skill_key"] in {item["key"] for item in weak}

    session = api.call(
        "POST",
        f"{path}/interview-drafts/{draft['id']}/interview-session",
        expect=201,
        token=token,
        headers={"Idempotency-Key": str(uuid4())},
        json={"topic_ids": [reasons[0]["topic_id"]]},
    )
    own = f"{path}/interview-sessions/{session['id']}"
    assert api.call("GET", f"{own}/topic-reasons", token=token) == {"reasons": reasons[:1]}
    issued = api.call("POST", f"{own}/connection-token", token=token)
    with InterviewClient(issued["token"]) as interview:
        [question] = interview.read_messages(1)
    assert (question.role, question.text) == ("interviewer", RUSSIAN_QUESTION)

    _, stranger = api.sign_up_verified()
    for route in (f"{path}/knowledge-profile", f"{path}/adaptive-interview", f"{own}/topic-reasons"):
        api.call("GET", route, expect=404, token=stranger)
    api.call("POST", f"{path}/adaptive-interview", expect=404, token=stranger, json=level)
    api.assert_llm_requests_expected()
