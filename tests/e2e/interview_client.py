import json
import socket
import struct
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from api_client import INTERVIEW_WS_URL
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

RECEIVE_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class Message:
    event_id: str
    seq: int
    role: str
    text: str


def read_refusal(token: str) -> str:
    """Connect with a token that must not work and return the code of the error."""
    with connect(INTERVIEW_WS_URL, proxy=None, open_timeout=RECEIVE_TIMEOUT_SECONDS) as socket_:
        socket_.send(json.dumps({"type": "hello", "protocol_version": 1, "token": token, "last_event_id": None}))
        frame = json.loads(socket_.recv(timeout=RECEIVE_TIMEOUT_SECONDS))
        assert frame["type"] == "error", frame
        return frame["code"]


class InterviewClient:
    """One WebSocket connection to the live interview."""

    def __init__(self, token: str, last_event_id: str | None = None) -> None:
        self._socket = connect(INTERVIEW_WS_URL, proxy=None, open_timeout=RECEIVE_TIMEOUT_SECONDS)
        self._send(type="hello", protocol_version=1, token=token, last_event_id=last_event_id)
        self.ready = self._receive()
        assert self.ready["type"] == "ready", self.ready

    def __enter__(self) -> "InterviewClient":
        return self

    def __exit__(self, *_: object) -> None:
        self._socket.close()

    def send_answer(self, text: str, turn_id: str | None = None) -> str:
        turn_id = turn_id or str(uuid4())
        self._send(type="candidate_message", turn_id=turn_id, text=text)
        return turn_id

    def send_hint_request(self, turn_id: str) -> None:
        self._send(type="request_hint", turn_id=turn_id)

    def send_skip(self, turn_id: str) -> None:
        self._send(type="skip_question", turn_id=turn_id)

    def send_end(self) -> None:
        self._send(type="end_session")

    def read_hint(self) -> dict[str, Any]:
        frame = self._receive()
        assert frame["type"] == "hint", frame
        return frame

    def read_error(self) -> str:
        frame = self._receive()
        assert frame["type"] == "error", frame
        return frame["code"]

    def wait_for_delta(self) -> None:
        """Return as soon as the next interviewer message has started to arrive."""
        while (frame := self._receive())["type"] != "interviewer_message_delta":
            assert frame["type"] == "interviewer_message_started", frame

    def read_messages(self, count: int) -> list[Message]:
        """Read complete messages, replayed or live, and check that streamed parts add up to the final text."""
        messages: list[Message] = []
        streamed = ""
        while len(messages) < count:
            frame = self._receive()
            match frame["type"]:
                case "interviewer_message_started":
                    streamed = ""
                case "interviewer_message_delta":
                    streamed += frame["delta"]
                case "interviewer_message_completed":
                    assert streamed in ("", frame["text"])
                    messages.append(Message(frame["event_id"], frame["seq"], "interviewer", frame["text"]))
                    streamed = ""
                case "transcript_entry":
                    messages.append(Message(frame["event_id"], frame["seq"], frame["role"], frame["text"]))
                case _:
                    raise AssertionError(f"Unexpected frame: {frame}")
        return messages

    def read_session_completed(self) -> None:
        frame = self._receive()
        assert frame["type"] == "session_completed", frame

    def assert_nothing_pending(self) -> None:
        """Check that the server has nothing more to send: the reply to a ping must be the next frame."""
        self._send(type="ping")
        frame = self._receive()
        assert frame["type"] == "pong", frame

    def read_close(self) -> tuple[str | None, int]:
        """Read until the server closes the connection and return the code of the last error and of the close frame."""
        error_code = None
        try:
            while True:
                frame = self._receive()
                if frame["type"] == "error":
                    error_code = frame["code"]
        except ConnectionClosed as closed:
            assert closed.rcvd is not None, "the connection was lost without a close frame"
            return error_code, closed.rcvd.code

    def drop(self) -> None:
        """Reset the TCP connection without a WebSocket close handshake, like a lost network."""
        raw = self._socket.socket
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        raw.shutdown(socket.SHUT_RD)
        self._socket.close_socket()

    def _send(self, **payload: Any) -> None:
        self._socket.send(json.dumps(payload))

    def _receive(self) -> dict[str, Any]:
        return json.loads(self._socket.recv(timeout=RECEIVE_TIMEOUT_SECONDS))
