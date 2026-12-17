from dataclasses import dataclass

from api_client import ApiClient, has_file, wait_until
from cv_pdf import build_cv_pdf
from interview_client import InterviewClient, Message
from scenario import CLOSING, DRAFT_BRIEF, REPORT_SUMMARY, TEMPLATE, TURNS
from test_database_roles import run

CANDIDATE_EMAIL = "candidate@example.com"


@dataclass(frozen=True)
class Vacancy:
    employer_email: str
    token: str
    organization_url: str
    url: str


def test_employer_flow(api: ApiClient) -> None:
    vacancy = create_active_vacancy(api)
    invitation = api.call(
        "POST", f"{vacancy.url}/invitations", expect=201, token=vacancy.token, json={"email": CANDIDATE_EMAIL}
    )

    attempt_id, attempt_token = start_attempt(api, invitation["invitation_token"])
    attempt_url = f"/api/public/attempts/{attempt_id}"
    interview_token = api.call("POST", f"{attempt_url}/interview-token", token=attempt_token)["interview_token"]

    live_messages = run_interview_with_reconnect(interview_token)
    assert_stored_transcript(interview_token, live_messages)

    assert_report(api, vacancy, attempt_id)
    assert_employer_email(api, vacancy)
    assert_erasure(api, vacancy, attempt_id)
    api.assert_llm_requests_expected()


def create_active_vacancy(api: ApiClient) -> Vacancy:
    user, token = api.sign_up_verified()
    organization = api.call("POST", "/api/v1/orgs", expect=201, token=token, json={"name": "E2E Company"})
    assert [item["org_id"] for item in api.call("GET", "/api/v1/orgs/mine", token=token)] == [organization["org_id"]]

    organization_url = f"/api/v1/organizations/{organization['org_id']}"
    vacancy = api.call(
        "POST",
        f"{organization_url}/vacancies",
        expect=201,
        token=token,
        json={
            "title": "Backend Developer",
            "job_description": "Build inventory services",
            "seniority": "middle",
            "language": "en",
            "template": {**TEMPLATE, "brief": "Initial version"},
        },
    )
    assert vacancy["status"] == "draft"
    url = f"{organization_url}/vacancies/{vacancy['id']}"

    draft = api.call("POST", f"{url}/template/draft", token=token, json={"brief": DRAFT_BRIEF})
    assert [focus["skill"] for focus in draft["criteria"]] == ["Async programming", "SQL tuning"]

    api.call("PUT", f"{url}/template", token=token, json=TEMPLATE)
    activated = api.call("POST", f"{url}/activate", token=token)
    assert (activated["status"], activated["active_template_version"]) == ("active", 1)
    return Vacancy(employer_email=user["email"], token=token, organization_url=organization_url, url=url)


def start_attempt(api: ApiClient, invitation_token: str) -> tuple[str, str]:
    """Open the invitation, upload the CV and wait until the interview may start."""
    invitation_url = f"/api/public/invitations/{invitation_token}"
    assert api.call("GET", invitation_url)["consent_required"] is True
    attempt = api.call("POST", f"{invitation_url}/start", json={"email": CANDIDATE_EMAIL, "consent_version": "e2e-1"})
    attempt_id, token = attempt["attempt_id"], attempt["attempt_token"]
    url = f"/api/public/attempts/{attempt_id}"
    api.call("POST", f"{url}/interview-token", expect=409, token=token)

    cv = ("cv.pdf", build_cv_pdf(), "application/pdf")
    api.call("POST", f"{url}/cv", expect=202, token=token, files={"file": cv})

    def finished_progress() -> dict | None:
        progress = api.call("GET", url, token=token)
        return progress if progress["status"] != "cv_processing" else None

    progress = wait_until(finished_progress, description="the candidate CV analysis", timeout=180)
    assert progress == {"status": "ready", "cv_status": "completed"}
    return attempt_id, token


def run_interview_with_reconnect(token: str) -> list[Message]:
    """Hold the interview, reconnect twice in the middle of a reply, and return what the client received."""
    first, second, third = TURNS

    with InterviewClient(token) as client:
        received = client.read_messages(1)
        assert contents(received) == [("interviewer", first.question)]
        client.assert_nothing_pending()
        turn_id = client.send_answer(first.answer)
        client.wait_for_delta()
        client.drop()

    with InterviewClient(token, last_event_id=received[-1].event_id) as client:
        replayed = client.read_messages(2)
        assert contents(replayed) == [("candidate", first.answer), ("interviewer", second.question)]
        client.assert_nothing_pending()
        received += replayed

        # The client never got a reply on the lost connection, so it may send the same turn again.
        client.send_answer(first.answer, turn_id)
        assert client.read_messages(1) == [replayed[-1]]
        client.assert_nothing_pending()

        client.send_answer(second.answer)
        client.wait_for_delta()

        # The server still holds the old connection, as after a network loss that it has not noticed.
        with InterviewClient(token, last_event_id=received[-1].event_id) as new_client:
            replayed = new_client.read_messages(2)
            assert contents(replayed) == [("candidate", second.answer), ("interviewer", third.question)]
            new_client.assert_nothing_pending()
            received += replayed

            new_client.send_answer(third.answer)
            received += new_client.read_messages(1)
            new_client.read_session_completed()
            new_client.assert_nothing_pending()
        assert client.read_close() == ("session_replaced", 4409)
    return received


def assert_stored_transcript(token: str, live_messages: list[Message]) -> None:
    """Check that the server stored every message exactly once and in order."""
    expected = [item for turn in TURNS for item in (("interviewer", turn.question), ("candidate", turn.answer))]
    expected.append(("interviewer", CLOSING))

    with InterviewClient(token) as client:
        transcript = client.read_messages(len(expected))
        client.read_session_completed()
        client.assert_nothing_pending()

    assert contents(transcript) == expected
    assert len({message.event_id for message in transcript}) == len(expected)
    sequence = [message.seq for message in transcript]
    assert sequence == sorted(set(sequence))
    assert [message for message in transcript if message in live_messages] == live_messages


def assert_report(api: ApiClient, vacancy: Vacancy, attempt_id: str) -> None:
    def completed_candidates() -> list[dict]:
        candidates = api.call("GET", f"{vacancy.url}/candidates", token=vacancy.token)
        return [item for item in candidates if item["report_available"]]

    candidates = wait_until(completed_candidates, description="the report reference", timeout=60)
    assert [(item["id"], item["status"]) for item in candidates] == [(attempt_id, "completed")]

    report_url = f"{vacancy.organization_url}/attempts/{attempt_id}/report"
    assert api.call("GET", report_url, token=vacancy.token)["report_version"] == 1

    overview = api.call("GET", f"{report_url}/overview", token=vacancy.token)
    assert overview["overall_summary"] == REPORT_SUMMARY
    assert overview["red_flags"] == []
    assert overview["coverage"] == {
        "focus_total": 2,
        "focus_assessed": 2,
        "required_total": 1,
        "required_assessed": 1,
        "questions_asked": 3,
    }
    summary = {
        item["focus_id"]: (item["verdict"], item["evidence_count"], item["covered_must_cover"])
        for item in overview["focus"]
    }
    assert summary == {"python": ("strong", 1, ["Concurrency limits"]), "databases": ("adequate", 1, [])}

    timelines = {
        focus_id: [
            (entry["question_text"], entry["answer_text"], entry["custom_question"])
            for entry in api.call("GET", f"{report_url}/focus/{focus_id}", token=vacancy.token)["timeline"]
        ]
        for focus_id in summary
    }
    first, second, third = TURNS
    assert timelines == {
        "python": [(first.question, first.answer, True)],
        "databases": [(second.question, second.answer, False), (third.question, third.answer, False)],
    }


def assert_employer_email(api: ApiClient, vacancy: Vacancy) -> None:
    text = api.wait_for_email(vacancy.employer_email, "An interview is complete")
    assert "E2E Company" in text
    assert CANDIDATE_EMAIL not in text and "http" not in text


def assert_erasure(api: ApiClient, vacancy: Vacancy, attempt_id: str) -> None:
    """The CV of a candidate is in Platform Core, and it disappears with the other data of the attempt."""
    result = (
        "SELECT r.status, r.data IS NOT NULL AS has_data FROM legacy_cv_results r"
        f" JOIN candidate_attempts a ON a.cv_correlation_id = r.correlation_id WHERE a.id = '{attempt_id}'"
    )
    assert [tuple(row) for row in run("core_app", result)] == [("completed", True)]
    api.call("DELETE", f"{vacancy.organization_url}/attempts/{attempt_id}/data", expect=204, token=vacancy.token)
    assert [tuple(row) for row in run("core_app", result)] == [("erased", False)]
    assert not has_file(f"assessment-cvs/{attempt_id}/")


def contents(messages: list[Message]) -> list[tuple[str, str]]:
    return [(message.role, message.text) for message in messages]
