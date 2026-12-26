"""Interview Runtime dies while it writes a reply, and the interview goes on after its restart."""

import time
from collections import Counter
from uuid import uuid4

import httpx
import pytest
from api_client import FAKE_LLM_URL, INTERVIEW_URL, ApiClient, wait_until
from interview_client import InterviewClient, Message
from test_database_roles import run
from test_interview_lifecycle import (
    DELIVERY_TIMEOUT_SECONDS,
    INTRO_ANSWER,
    REPORT_SUBJECT,
    UNCLEAR_ANSWER,
    Interview,
    start_interview,
)
from websockets.exceptions import ConnectionClosed

# The lock of the killed process keeps the session busy for up to 15 seconds.
BUSY_SECONDS = 30


class RestartClient(InterviewClient):
    def read_reply(self, answer: str, turn_id: str) -> Message:
        """Read the reply to an answer that the killed process has stored. While the session is busy, send it again."""
        deadline = time.monotonic() + BUSY_SECONDS
        while (frame := self._receive())["type"] != "interviewer_message_completed":
            if frame["type"] == "error":
                assert (frame["code"], frame["retryable"]) == ("session_busy", True), frame
                assert time.monotonic() < deadline, "the session stays busy after the restart"
                time.sleep(1)
                self.send_answer(answer, turn_id)
            else:
                assert frame["type"] in ("interviewer_message_started", "interviewer_message_delta"), frame
        return Message(frame["event_id"], frame["seq"], "interviewer", frame["text"])


def responds(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2, trust_env=False).status_code == 200
    except httpx.TransportError:
        return False


def ask_script(action: str) -> None:
    print(f"RUNTIME_OUTAGE: {action}", flush=True)


def stored_answers(interview: Interview) -> Counter[str]:
    rows = run(
        "interview_app",
        "SELECT payload ->> 'text' AS text FROM interview.session_events"
        f" WHERE session_id = '{interview.session_id}' AND event_type = 'candidate_message'",
    )
    return Counter(row["text"] for row in rows)


def new_token(api: ApiClient, interview: Interview) -> str:
    path = f"/api/v1/workspaces/{interview.workspace_id}/interview-sessions/{interview.session_id}/connection-token"
    return api.call("POST", path, token=interview.access_token)["token"]


@pytest.mark.runtime_outage
def test_interview_survives_the_death_of_runtime_in_the_middle_of_a_reply(api: ApiClient) -> None:
    interview = start_interview(api)
    with InterviewClient(interview.token) as client:
        received = client.read_messages(1)
        client.send_answer(INTRO_ANSWER)
        received += client.read_messages(1)

        # Without the model the reply cannot be finished before the process is killed.
        ask_script("hold")
        wait_until(lambda: not responds(f"{FAKE_LLM_URL}/health"), description="the pause of the model", timeout=60)
        turn_id = client.send_answer(UNCLEAR_ANSWER)
        wait_until(lambda: UNCLEAR_ANSWER in stored_answers(interview), description="the stored answer", timeout=30)
        ask_script("kill")
        with pytest.raises(ConnectionClosed) as closed:
            client.read_messages(1)
    assert closed.value.rcvd is None, "Runtime had time to say goodbye"

    wait_until(lambda: not responds(f"{INTERVIEW_URL}/health"), description="the end of Runtime", timeout=60)
    ask_script("release")
    ask_script("start")
    wait_until(lambda: responds(f"{INTERVIEW_URL}/health/ready"), description="the start of Runtime", timeout=120)

    token = new_token(api, interview)
    with RestartClient(token, last_event_id=received[-1].event_id) as client:
        [answer] = client.read_messages(1)
        assert (answer.role, answer.text) == ("candidate", UNCLEAR_ANSWER)
        received += [answer, client.read_reply(UNCLEAR_ANSWER, turn_id)]
        client.assert_nothing_pending()
        client.send_skip(str(uuid4()))
        received += client.read_messages(1)
        client.send_end()
        client.read_session_completed()

    check_transcript(token, received)
    assert stored_answers(interview)[INTRO_ANSWER] == stored_answers(interview)[UNCLEAR_ANSWER] == 1
    wait_until(
        lambda: (interview.status(), interview.report()["status"]) == ("completed", "ready"),
        description="the report",
        timeout=DELIVERY_TIMEOUT_SECONDS,
    )
    assert interview.counters() == (1, 0)
    # It fails when a second email has come.
    api.wait_for_email(interview.email, REPORT_SUBJECT)
    api.assert_llm_requests_expected()


def check_transcript(token: str, received: list[Message]) -> None:
    """A new client gets everything that the person saw, once and in order."""
    with InterviewClient(token) as client:
        # Four messages of the interviewer, two answers and the skip.
        transcript = client.read_messages(7)
        client.read_session_completed()
        client.assert_nothing_pending()
    assert [message for message in transcript if message in received] == received
    assert [message.role for message in transcript] == ["interviewer", "candidate"] * 3 + ["interviewer"]
    sequence = [message.seq for message in transcript]
    assert sequence == sorted(set(sequence))
    assert len({message.event_id for message in transcript}) == len(transcript)
