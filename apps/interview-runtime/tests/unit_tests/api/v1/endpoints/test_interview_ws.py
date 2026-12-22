from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.websockets import WebSocketDisconnect
from shared_models.feature_flags.flags import feature_enabled
from src.api.v1.router import router
from src.config import settings
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.session_paused import SessionPaused
from src.domain.exceptions.interview_context_errors import (
    InterviewContextNotFoundError,
    InterviewNotReadyError,
)
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.interview_context import InterviewContext

from tests.conftest import PUBLIC_KEY
from tests.fakes.builders import build_context
from tests.fakes.stack import FakeStack
from tests.fakes.tokens import mint_core_token, mint_interview_token

URL = "/api/v1/interview/ws"


@pytest.fixture(autouse=True)
def enabled_flag(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "true")
    monkeypatch.setattr(settings.jwt_settings, "public_key", PUBLIC_KEY)
    feature_enabled.cache_clear()
    yield
    feature_enabled.cache_clear()


@pytest.fixture
def context() -> InterviewContext:
    return build_context(CvPolicy.REQUIRED)


class Backend:
    def __init__(
        self, context: InterviewContext, error: Exception | None = None, cv: CandidateCv | None = CandidateCv()
    ) -> None:
        self.stack = FakeStack(context=context, context_error=error, cv=cv)
        self.context_client = self.stack.context_client
        self.journal = self.stack.event_repository
        self.publisher = self.stack.publisher

    def client(self) -> TestClient:
        app = FastAPI()
        app.include_router(router)
        app.state.container = self.stack.container
        return TestClient(app)


def hello(token: str, **overrides: object) -> dict[str, object]:
    return {"type": "hello", "protocol_version": 1, "token": token} | overrides


def receive_until(websocket, message_type: str) -> list[dict]:
    received = []
    while True:
        message = websocket.receive_json()
        received.append(message)
        if message["type"] == message_type:
            return received


def test_hello_returns_ready_and_streams_the_first_question(context: InterviewContext) -> None:
    backend = Backend(context)
    last_event_id = str(uuid4())

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(mint_interview_token(context.session_id), last_event_id=last_event_id))
        ready = websocket.receive_json()
        first = receive_until(websocket, "interviewer_message_completed")

    assert ready["type"] == "ready"
    assert ready["attempt_id"] == str(context.session_id)
    assert ready["question_count"] == context.template.question_count
    assert ready["last_event_id"] == last_event_id
    assert [m["type"] for m in first] == [
        "interviewer_message_started",
        "interviewer_message_delta",
        "interviewer_message_delta",
        "interviewer_message_completed",
    ]
    assert first[-1]["text"] == "Question about databases please."
    assert backend.context_client.requested == [context.session_id]


def test_attempt_id_is_not_read_from_the_url(context: InterviewContext) -> None:
    backend = Backend(context)

    with backend.client().websocket_connect(f"{URL}?attempt_id={uuid4()}") as websocket:
        websocket.send_json(hello(mint_interview_token(context.session_id)))
        receive_until(websocket, "interviewer_message_completed")

    assert backend.context_client.requested == [context.session_id]


def test_candidate_answer_gets_the_next_streamed_question(context: InterviewContext) -> None:
    with Backend(context).client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(mint_interview_token(context.session_id)))
        receive_until(websocket, "interviewer_message_completed")

        websocket.send_json({"type": "ping"})
        assert websocket.receive_json() == {"type": "pong"}

        turn_id = str(uuid4())
        websocket.send_json({"type": "candidate_message", "turn_id": turn_id, "text": "I would use EXPLAIN"})
        reply = receive_until(websocket, "interviewer_message_completed")
        assert reply[-1]["turn_id"] == turn_id

        websocket.send_text("not json")
        assert websocket.receive_json()["code"] == "invalid_message"


def test_disconnect_pauses_and_reconnect_replays_the_transcript(context: InterviewContext) -> None:
    backend = Backend(context)
    token = mint_interview_token(context.session_id)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token))
        receive_until(websocket, "interviewer_message_completed")
        websocket.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "my answer"})
        receive_until(websocket, "interviewer_message_completed")

    events = backend.journal.events[context.session_id]
    assert isinstance(events[-1], SessionPaused)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token))
        ready = websocket.receive_json()
        transcript: list[dict[str, Any]] = []
        while len(transcript) < 3:
            transcript.append(websocket.receive_json())

    assert ready["type"] == "ready"
    assert [(m["type"], m["role"]) for m in transcript] == [
        ("transcript_entry", "interviewer"),
        ("transcript_entry", "candidate"),
        ("transcript_entry", "interviewer"),
    ]
    assert transcript[1]["text"] == "my answer"


def test_reconnect_with_last_event_id_replays_only_newer_events(context: InterviewContext) -> None:
    backend = Backend(context)
    token = mint_interview_token(context.session_id)
    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token))
        first = receive_until(websocket, "interviewer_message_completed")[-1]
        websocket.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "my answer"})
        receive_until(websocket, "interviewer_message_completed")

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token, last_event_id=first["event_id"]))
        websocket.receive_json()
        replayed = [websocket.receive_json(), websocket.receive_json()]

    assert [m["role"] for m in replayed] == ["candidate", "interviewer"]


def test_reconnect_delivers_a_reply_stored_after_the_replay_once(
    context: InterviewContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = Backend(context)
    token = mint_interview_token(context.session_id)
    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token))
        first = receive_until(websocket, "interviewer_message_completed")[-1]
        websocket.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "my answer"})
        reply = receive_until(websocket, "interviewer_message_completed")[-1]

    list_events = backend.journal.list_events
    reads = 0

    async def list_events_before_reply_until_the_replay(session_id: UUID) -> list:
        nonlocal reads
        reads += 1
        events = await list_events(session_id)
        return [event for event in events if event.seq < reply["seq"]] if reads <= 2 else events

    monkeypatch.setattr(backend.journal, "list_events", list_events_before_reply_until_the_replay)
    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token, last_event_id=first["event_id"]))
        websocket.receive_json()
        websocket.send_json({"type": "ping"})
        received = receive_until(websocket, "pong")[:-1]

    assert [(m["role"], m["text"]) for m in received] == [("candidate", "my answer"), ("interviewer", reply["text"])]
    assert received[-1]["event_id"] == reply["event_id"]


def receive_close(websocket) -> tuple[str, int]:
    """Return the code of the last error and of the close frame."""
    error = receive_until(websocket, "error")[-1]
    with pytest.raises(WebSocketDisconnect) as closed:
        websocket.receive_json()
    return error["code"], closed.value.code


def test_second_connection_replaces_the_first_one(context: InterviewContext) -> None:
    backend = Backend(context)
    token = mint_interview_token(context.session_id)

    with backend.client().websocket_connect(URL) as first:
        first.send_json(hello(token))
        question = receive_until(first, "interviewer_message_completed")[-1]
        with backend.client().websocket_connect(URL) as second:
            second.send_json(hello(token, last_event_id=question["event_id"]))
            assert second.receive_json()["type"] == "ready"
            assert receive_close(first) == ("session_replaced", 4409)

            second.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "my answer"})
            assert receive_until(second, "interviewer_message_completed")[-1]["text"]
            assert not any(isinstance(event, SessionPaused) for event in backend.journal.events[context.session_id])


def test_write_of_a_replaced_connection_closes_it_before_the_next_check(
    context: InterviewContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "interview_connection_check_seconds", 3600)
    backend = Backend(context)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(mint_interview_token(context.session_id)))
        receive_until(websocket, "interviewer_message_completed")
        stored = list(backend.journal.events[context.session_id])
        backend.journal.epochs[context.session_id] += 1
        websocket.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "my answer"})

        assert receive_close(websocket) == ("session_replaced", 4409)

    assert backend.journal.events[context.session_id] == stored


def test_erased_session_is_closed_and_cannot_be_opened_again(context: InterviewContext) -> None:
    backend = Backend(context)
    token = mint_interview_token(context.session_id)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token))
        receive_until(websocket, "interviewer_message_completed")
        backend.journal.erased.add(context.session_id)
        assert receive_close(websocket) == ("assessment_unavailable", 1011)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(token))
        error = websocket.receive_json()
        assert (error["type"], error["code"]) == ("error", "assessment_unavailable")
        with pytest.raises(WebSocketDisconnect) as closed:
            websocket.receive_json()
        assert closed.value.code == 1011


def test_other_text_for_a_stored_turn_is_reported_and_the_connection_stays_open(context: InterviewContext) -> None:
    turn = {"type": "candidate_message", "turn_id": str(uuid4())}

    with Backend(context).client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(mint_interview_token(context.session_id)))
        receive_until(websocket, "interviewer_message_completed")
        websocket.send_json(turn | {"text": "my answer"})
        reply = receive_until(websocket, "interviewer_message_completed")[-1]
        websocket.send_json(turn | {"text": "another answer"})
        error = websocket.receive_json()
        websocket.send_json(turn | {"text": "my answer"})
        repeated = websocket.receive_json()

    assert (error["type"], error["code"], error["retryable"]) == ("error", "turn_conflict", False)
    assert repeated == reply


def expect_rejection(client: TestClient, first_message: dict[str, object] | str) -> tuple[str, int]:
    with client.websocket_connect(URL) as websocket:
        if isinstance(first_message, str):
            websocket.send_text(first_message)
        else:
            websocket.send_json(first_message)
        error = websocket.receive_json()
        with pytest.raises(WebSocketDisconnect) as closed:
            websocket.receive_json()
    return error["code"], closed.value.code


def test_invalid_token_is_rejected(context: InterviewContext) -> None:
    backend = Backend(context)

    assert expect_rejection(backend.client(), hello("garbage")) == ("unauthorized", 1008)
    assert backend.context_client.requested == []


def test_unsupported_protocol_version_is_rejected(context: InterviewContext) -> None:
    message = hello(mint_interview_token(context.session_id), protocol_version=99)

    assert expect_rejection(Backend(context).client(), message) == ("unsupported_protocol_version", 1008)


@pytest.mark.parametrize("first_message", ["not json", {"type": "ping"}])
def test_first_message_must_be_hello(context: InterviewContext, first_message: dict[str, object] | str) -> None:
    assert expect_rejection(Backend(context).client(), first_message) == ("invalid_message", 1008)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (InterviewNotReadyError(), ("assessment_not_ready", 1008)),
        (InterviewContextNotFoundError(), ("assessment_unavailable", 1011)),
    ],
)
def test_context_failures_are_reported(context: InterviewContext, error: Exception, expected: tuple[str, int]) -> None:
    client = Backend(context, error=error).client()

    assert expect_rejection(client, hello(mint_interview_token(context.session_id))) == expected


def test_missing_cv_for_a_required_policy_closes_the_connection(context: InterviewContext) -> None:
    backend = Backend(context, cv=None)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(mint_interview_token(context.session_id)))
        websocket.receive_json()
        assert websocket.receive_json()["code"] == "assessment_not_ready"
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_missing_hello_times_out(context: InterviewContext, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "interview_hello_timeout_seconds", 0.05)

    with Backend(context).client().websocket_connect(URL) as websocket:
        assert websocket.receive_json()["code"] == "invalid_message"


@pytest.fixture
def disabled_flag(monkeypatch: pytest.MonkeyPatch, enabled_flag: None) -> None:
    monkeypatch.setenv("FEATURE_EMPLOYER_ASSESSMENT_DEMO", "false")
    feature_enabled.cache_clear()


@pytest.mark.usefixtures("disabled_flag")
def test_old_path_is_closed_when_its_feature_is_disabled(context: InterviewContext) -> None:
    backend = Backend(context)

    rejection = expect_rejection(backend.client(), hello(mint_interview_token(context.session_id)))

    assert rejection == ("unauthorized", 1008)
    assert backend.context_client.requested == []


@pytest.mark.usefixtures("disabled_flag")
@pytest.mark.parametrize("kind", ["personal", "corporate"])
def test_session_of_core_uses_the_same_protocol_and_ignores_the_flag_of_the_old_path(kind: str) -> None:
    context = build_context(CvPolicy.REQUIRED, kind)
    backend = Backend(context)

    with backend.client().websocket_connect(URL) as websocket:
        websocket.send_json(hello(mint_core_token(context.session_id)))
        ready = websocket.receive_json()
        first = receive_until(websocket, "interviewer_message_completed")

    assert (ready["type"], ready["attempt_id"]) == ("ready", str(context.session_id))
    assert first[-1]["text"] == "Question about databases please."
    assert backend.stack.other_context_client.requested == []


def connect_core(backend: Backend, context: InterviewContext):
    websocket = backend.client().websocket_connect(URL)
    return websocket, hello(mint_core_token(context.session_id))


def test_hint_skip_and_end_are_commands_of_the_protocol() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal")
    backend = Backend(context)
    connection, greeting = connect_core(backend, context)

    with connection as websocket:
        websocket.send_json(greeting)
        receive_until(websocket, "interviewer_message_completed")

        hint_id, skip_id = str(uuid4()), str(uuid4())
        websocket.send_json({"type": "request_hint", "turn_id": hint_id})
        hint = websocket.receive_json()
        websocket.send_json({"type": "skip_question", "turn_id": skip_id})
        reply = receive_until(websocket, "interviewer_message_completed")
        websocket.send_json({"type": "end_session"})
        end = websocket.receive_json()
        websocket.send_json({"type": "skip_question", "turn_id": str(uuid4())})
        refusal = websocket.receive_json()

    assert (hint["type"], hint["turn_id"], hint["text"]) == ("hint", hint_id, backend.stack.hint_writer.text)
    assert reply[-1]["turn_id"] == skip_id
    assert end["type"] == "session_completed"
    assert refusal["code"] == "session_completed"


def test_hint_is_replayed_in_its_place_after_a_reconnect() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal")
    backend = Backend(context)
    connection, greeting = connect_core(backend, context)
    with connection as websocket:
        websocket.send_json(greeting)
        receive_until(websocket, "interviewer_message_completed")
        websocket.send_json({"type": "request_hint", "turn_id": str(uuid4())})
        hint = websocket.receive_json()
        websocket.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "my answer"})
        receive_until(websocket, "interviewer_message_completed")

    connection, greeting = connect_core(backend, context)
    with connection as websocket:
        websocket.send_json(greeting)
        replay = [websocket.receive_json() for _ in range(5)]

    assert [message["type"] for message in replay] == [
        "ready",
        "transcript_entry",
        "hint",
        "transcript_entry",
        "transcript_entry",
    ]
    assert replay[2] == hint


def test_first_answer_after_the_deadline_closes_the_connection() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal")
    backend = Backend(context)
    connection, greeting = connect_core(backend, context)

    with connection as websocket:
        websocket.send_json(greeting)
        receive_until(websocket, "interviewer_message_completed")
        assert context.start_deadline is not None
        backend.stack.now = context.start_deadline + timedelta(seconds=1)
        websocket.send_json({"type": "candidate_message", "turn_id": str(uuid4()), "text": "too late"})
        error = websocket.receive_json()
        with pytest.raises(WebSocketDisconnect) as closed:
            websocket.receive_json()

    assert (error["code"], error["retryable"], closed.value.code) == ("session_expired", False, 1008)
