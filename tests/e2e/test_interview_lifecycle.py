"""The answers of a person reach Core as events: the charge, the end, the cost of the models and then the report."""

import time
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
import pytest
from api_client import FAKE_LLM_URL, PLATFORM_CORE_URL, ApiClient, wait_until
from interview_client import InterviewClient
from scenario import HINT, RUSSIAN_QUESTION, RUSSIAN_SUMMARY, TURNS
from test_database_roles import ISOLATED_TABLES, run

INTRO_ANSWER = "Пишу на Python три года."
# The evaluator finds no evidence in this answer, so the skip gives the only one.
UNCLEAR_ANSWER = TURNS[1].answer
DELIVERY_TIMEOUT_SECONDS = 60
REPORT_LIMIT_SECONDS = 60
REPORT_SUBJECT = "Your interview report is ready"


@dataclass(frozen=True)
class Interview:
    workspace_id: str
    session_id: str
    token: str
    email: str
    access_token: str

    def counters(self) -> tuple[int, int]:
        """Return the used and the reserved interviews."""
        [row] = run("core_app", f"SELECT used, reserved FROM usage_periods WHERE workspace_id = '{self.workspace_id}'")
        return row["used"], row["reserved"]

    def status(self) -> str:
        [row] = run("core_service", f"SELECT status FROM interview_sessions WHERE id = '{self.session_id}'")
        return row["status"]

    def tokens(self) -> tuple[int, int]:
        """Return the input and the output tokens that Core has counted for the interview."""
        [row] = run(
            "core_app",
            "SELECT coalesce(sum(input_tokens), 0) AS input, coalesce(sum(output_tokens), 0) AS output"
            f" FROM credit_ledger WHERE kind = 'model_usage' AND operation_id = '{self.session_id}'",
        )
        return row["input"], row["output"]

    def report(self) -> dict[str, Any]:
        """Return the report, or an empty one while Core has none."""
        rows = run(
            "core_service",
            "SELECT a.status, a.overall_score, a.is_partial, a.algorithm_version, d.summary, d.prompt_version, d.model"
            " FROM assessments a LEFT JOIN assessment_details d ON d.assessment_id = a.id"
            f" WHERE a.session_id = '{self.session_id}'",
        )
        return dict(rows[0]) if rows else {"status": None}

    def evidence(self) -> list[Any]:
        return run(
            "interview_app",
            "SELECT payload -> 'evidence' ->> 'level' AS level FROM interview.session_events"
            f" WHERE session_id = '{self.session_id}' AND event_type = 'evidence_recorded'",
        )


def start_interview(api: ApiClient) -> Interview:
    """Start an interview in the personal workspace of a new person."""
    user, token = api.sign_up_verified()
    return start_own_interview(api, user["email"], token)


def start_own_interview(api: ApiClient, email: str, token: str) -> Interview:
    workspaces = api.call("GET", "/api/v1/workspaces", token=token)
    workspace_id = next(item["id"] for item in workspaces if item["kind"] == "personal")
    path = f"/api/v1/workspaces/{workspace_id}"

    def catalogue() -> list[dict[str, Any]]:
        return api.call("GET", f"{path}/training-catalogue", token=token)

    wait_until(catalogue, description="the system templates", timeout=30)
    template = next(item for item in catalogue() if item["key"] == "python")
    session = api.call(
        "POST",
        f"{path}/interview-sessions",
        expect=201,
        token=token,
        headers={"Idempotency-Key": str(uuid4())},
        json={"template_version_id": template["version_id"], "level": "junior", "language": "ru"},
    )
    issued = api.call("POST", f"{path}/interview-sessions/{session['id']}/connection-token", token=token)
    return Interview(workspace_id, session["id"], issued["token"], email, token)


def check_history(api: ApiClient, interview: Interview) -> None:
    """The person reads the interview with the skipped question back."""
    sessions = f"/api/v1/workspaces/{interview.workspace_id}/interview-sessions"
    [entry] = api.call("GET", sessions, token=interview.access_token)["interviews"]
    assert (entry["id"], entry["status"], entry["report"]["status"]) == (interview.session_id, "completed", "ready")

    path = f"{sessions}/{interview.session_id}"
    report = api.call("GET", f"{path}/report", token=interview.access_token)
    assert (report["overall_score"], report["is_partial"], report["summary"]) == (None, True, RUSSIAN_SUMMARY)
    [skipped] = [item for topic in report["topics"] for item in topic["answers"]]
    messages = api.call("GET", f"{path}/transcript", token=interview.access_token)["messages"]
    assert INTRO_ANSWER in [item["text"] for item in messages]
    assert [item["seq"] for item in messages if item["is_skipped"]] == [skipped["answer_seq"]]
    # The catalogue covers every topic of this template, so no model is asked for a close one.
    [weak] = api.call("GET", f"{path}/sources", token=interview.access_token)["topics"]
    assert (weak["is_approximate"], weak["matched_title"]) == (False, None)
    assert weak["sources"] and {item["language"] for item in weak["sources"]} == {"ru"}


def check_erasure(api: ApiClient, interview: Interview) -> None:
    """The person deletes the interview, and its text disappears from both services."""
    path = f"/api/v1/workspaces/{interview.workspace_id}/interview-sessions/{interview.session_id}"
    api.call("DELETE", path, expect=204, token=interview.access_token)
    for route in (path, f"{path}/transcript", f"{path}/report"):
        api.call("GET", route, expect=404, token=interview.access_token)
    journal = f"SELECT seq FROM interview.session_events WHERE session_id = '{interview.session_id}'"
    wait_until(lambda: not run("interview_app", journal), description="the deletion of the journal", timeout=60)
    assert interview.counters() == (1, 0)


def used_tokens(api: ApiClient, before: tuple[int, int]) -> tuple[int, int]:
    after = api.count_llm_tokens()
    return after[0] - before[0], after[1] - before[1]


def interview_requests(api: ApiClient) -> list[dict[str, str]]:
    """Return the level and the language of the requests to the model about the questions of all interviews."""
    return api.call("GET", f"{FAKE_LLM_URL}/interview-requests")


def test_first_answer_hint_skip_and_end_of_an_interview(api: ApiClient) -> None:
    interview, before = start_interview(api), api.count_llm_tokens()
    earlier = len(interview_requests(api))
    hint_id, skip_id = str(uuid4()), str(uuid4())

    with InterviewClient(interview.token) as client:
        client.read_messages(1)
        client.send_hint_request(str(uuid4()))
        assert client.read_error() == "hint_unavailable"
        assert interview.counters() == (0, 1)

        client.send_answer(INTRO_ANSWER)
        [question] = client.read_messages(1)
        assert question.text == RUSSIAN_QUESTION
        wait_until(
            lambda: interview.counters() == (1, 0),
            description="the charge for the first answer",
            timeout=DELIVERY_TIMEOUT_SECONDS,
        )
        assert interview.status() == "in_progress"

        client.send_hint_request(hint_id)
        hint = client.read_hint()
        client.send_hint_request(hint_id)
        assert hint["text"] == HINT and client.read_hint() == hint
        client.send_answer(UNCLEAR_ANSWER)
        client.read_messages(1)

        client.send_skip(skip_id)
        reply = client.read_messages(1)
        client.send_skip(skip_id)
        assert client.read_messages(1) == reply

        ended = time.monotonic()
        client.send_end()
        client.read_session_completed()
        client.send_end()
        client.read_session_completed()

    wait_until(
        lambda: interview.status() == "completed",
        description="the end of the interview in Core",
        timeout=DELIVERY_TIMEOUT_SECONDS,
    )
    assert interview.counters() == (1, 0)
    assert [row["level"] for row in interview.evidence()] == ["weak"]
    wait_until(lambda: interview.report()["status"] == "ready", description="the report", timeout=REPORT_LIMIT_SECONDS)
    # The limit of the specification for the whole way from the end of the interview to the texts.
    took = time.monotonic() - ended
    assert took <= REPORT_LIMIT_SECONDS, f"The report was ready {took:.0f} s after the end of the interview"
    # What the person chose is what the model gets for the questions, the hint and the evaluation.
    requests = interview_requests(api)[earlier:]
    assert {item["kind"] for item in requests} == {"question", "hint", "evaluation"}
    assert {(item["level"], item["language"]) for item in requests} == {("junior", "ru")}
    assert interview.report() == {
        "status": "ready",
        # Most of the required topics have no answer.
        "overall_score": None,
        "is_partial": True,
        "algorithm_version": "scoring-2",
        "summary": RUSSIAN_SUMMARY,
        "prompt_version": "report-texts-3",
        "model": "openai:gpt-4o-mini",
    }
    assert f"session_id={interview.session_id}" in api.wait_for_email(interview.email, REPORT_SUBJECT)
    check_history(api, interview)
    expected = used_tokens(api, before)
    wait_until(
        lambda: interview.tokens() == expected,
        description=f"the usage of the models {expected}",
        timeout=DELIVERY_TIMEOUT_SECONDS,
    )
    check_erasure(api, interview)
    api.assert_llm_requests_expected()


def is_core_ready() -> bool:
    try:
        return httpx.get(f"{PLATFORM_CORE_URL}/health/ready", timeout=2).status_code == 200
    except httpx.TransportError:
        return False


@pytest.mark.core_outage
def test_interview_goes_on_without_core_and_the_events_come_later(api: ApiClient) -> None:
    interview, before = start_interview(api), api.count_llm_tokens()

    with InterviewClient(interview.token) as client:
        client.read_messages(1)
        print("CORE_OUTAGE: stop", flush=True)
        wait_until(lambda: not is_core_ready(), description="the stop of Core", timeout=60)

        client.send_answer(INTRO_ANSWER)
        client.read_messages(1)
        client.send_skip(str(uuid4()))
        client.read_messages(1)
        client.send_end()
        client.read_session_completed()
    assert interview.counters() == (0, 1)
    assert interview.status() == "created"

    print("CORE_OUTAGE: start", flush=True)
    wait_until(is_core_ready, description="the start of Core", timeout=120)
    wait_until(
        lambda: (interview.status(), interview.counters()) == ("completed", (1, 0)),
        description="the delayed events",
        timeout=DELIVERY_TIMEOUT_SECONDS,
    )
    wait_until(
        lambda: interview.report()["status"] == "ready", description="the report", timeout=DELIVERY_TIMEOUT_SECONDS
    )
    expected = used_tokens(api, before)
    wait_until(
        lambda: interview.tokens() == expected,
        description=f"the usage of the models {expected}",
        timeout=DELIVERY_TIMEOUT_SECONDS,
    )
    api.assert_llm_requests_expected()


def test_core_sees_the_rows_of_the_workspace_that_the_transaction_entered(api: ApiClient) -> None:
    interviews = [start_interview(api) for _ in range(2)]
    count = "SELECT count(*) AS seen FROM interview_sessions"
    for table in ISOLATED_TABLES:
        assert run("core_app", f"SELECT * FROM {table}") == []
    for interview in interviews:
        enter = f"SELECT set_config('app.workspace_id', '{interview.workspace_id}', true)"
        [row] = run("core_app", "BEGIN", enter, "SELECT workspace_id::text FROM interview_sessions")
        assert row["workspace_id"] == interview.workspace_id
        # The setting does not stay in a connection that goes back to the pool.
        assert run("core_app", "BEGIN", enter, "COMMIT", count)[0]["seen"] == 0
    assert run("core_service", count)[0]["seen"] >= len(interviews)
