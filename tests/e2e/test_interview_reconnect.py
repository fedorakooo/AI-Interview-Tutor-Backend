"""An interview about a template of an organization that loses its connection twice, up to its report."""

from typing import Any
from uuid import uuid4

from api_client import ApiClient, wait_until
from cv_pdf import build_cv_pdf
from interview_client import InterviewClient, Message
from platform_admin import give_team_plan, sign_up_platform_admin
from scenario import CLOSING, REPORT_SUMMARY, TEMPLATE, TURNS
from test_workspaces import create_organization


def test_interview_survives_reconnects_and_reports_every_topic(api: ApiClient) -> None:
    _, token = api.sign_up_verified()
    workspace_id = create_organization(api, token, "Reconnects")
    give_team_plan(api, sign_up_platform_admin(api), workspace_id, seats=1)
    workspace = f"/api/v1/workspaces/{workspace_id}"
    api.call("PATCH", workspace, token=token, json={"personal_features_enabled": True})

    content = {"title": "Backend", "template": TEMPLATE}
    template = api.call("POST", f"{workspace}/training-templates", expect=201, token=token, json=content)
    version = api.call("POST", f"{workspace}/training-templates/{template['id']}/versions", expect=201, token=token)
    # With a CV the interview starts with a question about a topic and not with an introduction.
    cv = api.upload_cv(token, workspace_id, ("cv.pdf", build_cv_pdf(), "application/pdf"))
    session = api.call(
        "POST",
        f"{workspace}/interview-sessions",
        expect=201,
        token=token,
        headers={"Idempotency-Key": str(uuid4())},
        json={"template_version_id": version["id"], "cv_id": cv["id"]},
    )
    path = f"{workspace}/interview-sessions/{session['id']}"
    connection_token = api.call("POST", f"{path}/connection-token", token=token)["token"]

    live_messages = run_interview_with_reconnects(connection_token)
    assert_stored_transcript(connection_token, live_messages)
    assert_report(api, path, token)
    api.assert_llm_requests_expected()


def run_interview_with_reconnects(token: str) -> list[Message]:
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


def assert_report(api: ApiClient, path: str, token: str) -> None:
    def ready() -> dict[str, Any] | None:
        interview = api.call("GET", path, token=token)
        is_ready = interview["report"] and interview["report"]["status"] == "ready"
        return api.call("GET", f"{path}/report", token=token) if is_ready else None

    report = wait_until(ready, description="the report", timeout=60)
    assert (report["overall_score"], report["is_partial"], report["summary"]) == (80, False, REPORT_SUMMARY)
    topics = {item["topic_id"]: (item["verdict"], item["covered"], item["missed"]) for item in report["topics"]}
    assert topics == {
        "python": ("strong", ["Concurrency limits"], []),
        "databases": ("adequate", [], ["Indexes"]),
    }

    # The same two texts as in the transcript, found by the number that the report gives.
    messages = {item["seq"]: item["text"] for item in api.call("GET", f"{path}/transcript", token=token)["messages"]}
    answers = {
        item["topic_id"]: [messages[answer["answer_seq"]] for answer in item["answers"]] for item in report["topics"]
    }
    assert answers == {"python": [TURNS[0].answer], "databases": [TURNS[2].answer]}


def contents(messages: list[Message]) -> list[tuple[str, str]]:
    return [(message.role, message.text) for message in messages]
