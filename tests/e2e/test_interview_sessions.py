"""Core creates an interview, and the first connection of Interview Runtime reads its context from Core."""

from typing import Any
from uuid import uuid4

from api_client import PLATFORM_CORE_URL, ApiClient, wait_until
from interview_client import InterviewClient, read_refusal
from platform_admin import give_team_plan, sign_up_platform_admin
from scenario import JOB_ANSWER, JOB_LEVEL, JOB_QUOTE, JOB_TEXT, RUSSIAN_QUESTION, RUSSIAN_SUMMARY
from test_workspaces import create_organization, invite_and_accept


def test_interview_from_the_creation_to_the_first_question(api: ApiClient) -> None:
    (_, owner_token), (member, token) = api.sign_up_verified(), api.sign_up_verified()
    organization_id = create_organization(api, owner_token, "Interviews")
    give_team_plan(api, sign_up_platform_admin(api), organization_id, seats=2)
    invite_and_accept(api, organization_id, owner_token, member["email"], token, "member")
    workspace = f"/api/v1/workspaces/{organization_id}"

    def catalogue() -> list[dict[str, Any]]:
        return api.call("GET", f"{workspace}/training-catalogue", token=token)

    wait_until(catalogue, description="the system templates", timeout=30)
    template = next(item for item in catalogue() if item["key"] == "python")
    request: dict[str, Any] = {
        "headers": {"Idempotency-Key": str(uuid4())},
        "json": {"template_version_id": template["version_id"], "level": "junior", "language": "ru"},
    }
    sessions = f"{workspace}/interview-sessions"
    assert api.call("POST", sessions, expect=403, token=token, **request)["code"] == "SELF_TRAINING_DISABLED"
    api.call("PATCH", workspace, token=owner_token, json={"personal_features_enabled": True})

    session = api.call("POST", sessions, expect=201, token=token, **request)
    assert api.call("POST", sessions, token=token, **request) == session
    request["headers"] = {"Idempotency-Key": str(uuid4())}
    second = api.call("POST", sessions, expect=409, token=token, **request)
    assert (second["code"], second["active_session_id"]) == ("INTERVIEW_SESSION_ACTIVE", session["id"])

    issued = api.call("POST", f"{sessions}/{session['id']}/connection-token", token=token)
    with InterviewClient(issued["token"]) as interview:
        [question] = interview.read_messages(1)
    assert (question.role, question.text) == ("interviewer", RUSSIAN_QUESTION)

    # The token is still valid, so only the second check of the access stops the former member.
    members = f"{workspace}/members/{member['id']}"
    api.call("DELETE", members, expect=204, token=owner_token)
    api.call("POST", f"{sessions}/{session['id']}/connection-token", expect=404, token=token)
    assert read_refusal(issued["token"]) == "assessment_unavailable"
    api.assert_llm_requests_expected()


def test_interview_from_the_description_of_a_job_up_to_its_report(api: ApiClient) -> None:
    _, token = api.sign_up_verified()
    personal = next(item for item in api.call("GET", "/api/v1/workspaces", token=token) if item["kind"] == "personal")
    drafts = f"/api/v1/workspaces/{personal['id']}/interview-drafts"
    request = {"text": JOB_TEXT, "level": JOB_LEVEL, "language": "ru"}
    empty = api.call("POST", drafts, expect=422, token=token, json={**request, "text": " "})
    assert empty["code"] == "INTERVIEW_TEXT_EMPTY"

    draft = api.call("POST", drafts, expect=201, token=token, json=request)
    assert [topic["skill"] for topic in draft["topics"]] == ["SQL", "REST", "Docker"]
    kept = [topic["id"] for topic in draft["topics"][:2]]
    start = f"{drafts}/{draft['id']}/interview-session"
    chosen = {"headers": {"Idempotency-Key": str(uuid4())}, "json": {"topic_ids": kept}}
    session = api.call("POST", start, expect=201, token=token, **chosen)
    assert api.call("POST", start, token=token, **chosen) == session

    sessions = f"/api/v1/workspaces/{personal['id']}/interview-sessions"
    issued = api.call("POST", f"{sessions}/{session['id']}/connection-token", token=token)
    with InterviewClient(issued["token"]) as interview:
        [question] = interview.read_messages(1)
        assert (question.role, question.text) == ("interviewer", RUSSIAN_QUESTION)
        # The introduction and then three answers about each of the two topics.
        for _ in range(7):
            interview.send_answer(JOB_ANSWER)
            interview.read_messages(1)
        interview.read_session_completed()

    path = f"{sessions}/{session['id']}"

    def is_ready() -> bool:
        found = api.call("GET", path, token=token)
        return bool(found["report"]) and found["report"]["status"] == "ready"

    wait_until(is_ready, description="the report", timeout=60)
    report = api.call("GET", f"{path}/report", token=token)
    # SQL is strong and has 67 of 100, REST is weak.
    assert (report["overall_score"], report["is_partial"], report["summary"]) == (67, False, RUSSIAN_SUMMARY)
    topics = [(item["topic_id"], item["title"], item["verdict"]) for item in report["topics"]]
    assert topics == [(kept[0], "SQL", "strong"), (kept[1], "REST", "weak")]
    for topic in report["topics"]:
        assert topic["explanation"] and topic["improvement"]
        assert [answer["quotes"] for answer in topic["answers"]] == [[JOB_QUOTE]] * 3
    # The catalogue has no topic that is close to this one, and the report has no other links.
    [weak] = api.call("GET", f"{path}/sources", token=token)["topics"]
    assert (weak["topic_id"], weak["is_approximate"], weak["sources"]) == (kept[1], False, [])
    api.assert_llm_requests_expected()


def test_context_needs_the_service_token(api: ApiClient) -> None:
    api.call("GET", f"{PLATFORM_CORE_URL}/api/internal/interview-sessions/{uuid4()}/context", expect=401)
