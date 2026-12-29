import json
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import uuid4

from interview_client import InterviewClient
from websockets.exceptions import ConnectionClosed

from load.config import LoadConfig
from load.dialogue import answer_text
from load.interviews import Interview

FRAME_TIMEOUT_SECONDS = 60
CONNECT_ATTEMPTS = 5
RETRY_SECONDS = 1.0
MAX_RETRIES_PER_REPLY = 30
MAX_CONNECTION_FAILURES = 3
MIN_PAUSE_SECONDS = 1.0
MAX_DOWNTIME_SECONDS = 5.0
REPORT_TIMEOUT_SECONDS = 180.0
REPORT_POLL_SECONDS = 0.5


class SessionStoppedError(Exception):
    pass


class Drop(StrEnum):
    DURING_REPLY = "during_reply"
    BETWEEN_TURNS = "between_turns"


@dataclass(frozen=True)
class Delivery:
    """A complete message that the client received."""

    event_id: str
    seq: int
    role: str
    text: str


@dataclass
class Answer:
    turn: int
    turn_id: str
    text: str
    first_chunk_ms: float | None = None
    completed_ms: float | None = None
    # The connection was lost or the answer was sent again, so the time of the reply says nothing about the service.
    disturbed: bool = False
    # Seconds of the monotonic clock, which the fake LLM shares because all containers run on one kernel.
    sent_at: float | None = None


@dataclass
class SessionResult:
    number: int
    session_id: str = ""
    # The request to Platform Core that creates the session.
    creation_ms: float | None = None
    opened_at: float | None = None
    finished_at: float | None = None
    completion: tuple[str, int] | None = None
    deliveries: list[Delivery] = field(default_factory=list)
    replay: list[Delivery] = field(default_factory=list)
    replay_completion: tuple[str, int] | None = None
    # From the end of the interview at the client to the report in the API of Platform Core.
    report_seconds: float | None = None
    answers: list[Answer] = field(default_factory=list)
    planned_drops: int = 0
    drops: list[str] = field(default_factory=list)
    # Answers "session_busy" to a client that has just reconnected: the protocol asks it to try again.
    busy_after_reconnect: int = 0
    repeated: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class LoadClient(InterviewClient):
    """The e2e client with access to single frames and their time of arrival."""

    def receive(self) -> tuple[dict[str, Any], float]:
        raw = self._socket.recv(timeout=FRAME_TIMEOUT_SECONDS)
        return json.loads(raw), time.monotonic()

    def ping(self) -> None:
        self._send(type="ping")

    def close(self) -> None:
        self._socket.close()


def plan_drops(config: LoadConfig, number: int) -> dict[int, Drop]:
    """Choose the turns at which a session loses its connection: once during a reply and once between two turns."""
    chosen = random.Random(f"{config.seed}:drops").sample(range(1, config.sessions + 1), config.disconnecting_sessions)
    if number not in chosen:
        return {}
    # The last answer is left out: its reply closes the interview.
    last = config.answer_count - 1
    turns = random.Random(f"{config.seed}:drops:{number}").sample(range(1, last + 1), min(last, 2))
    return dict(zip(turns, Drop, strict=False))


class InterviewSession:
    """Plays one person from the first question to the end of the interview."""

    def __init__(self, config: LoadConfig, number: int, interview: Interview) -> None:
        self.result = SessionResult(number=number)
        self.opened = threading.Event()
        self._config = config
        self._interview = interview
        self._issue_token = interview.issue_token
        self._rng = random.Random(f"{config.seed}:pace:{number}")
        self._drops = plan_drops(config, number)
        self.result.planned_drops = len(self._drops)
        self._client: LoadClient | None = None
        self._replay_token: str | None = None
        self._streamed = ""
        self._known: set[str] = set()
        self._last_event_id: str | None = None
        self._connection_failures = 0

    def run(self) -> None:
        try:
            started = time.monotonic()
            self.result.session_id = self._interview.create()
            self.result.creation_ms = (time.monotonic() - started) * 1000
            self._hold_interview()
            self._read_replay()
            self._wait_for_report()
        except Exception as exc:
            # One broken session is a result of the run and must not stop the others.
            self.result.errors.append(f"session stopped: {type(exc).__name__}: {exc}")
        finally:
            self.opened.set()
            if self._client is not None:
                self._client.close()

    def _hold_interview(self) -> None:
        result, config = self.result, self._config
        self._connect()
        self._wait_for_reply(None)
        result.opened_at = time.time()
        self.opened.set()

        started = time.monotonic()
        interval = config.duration_seconds / config.answer_count
        turn = 0
        while result.completion is None:
            turn += 1
            if turn > config.answer_count:
                raise SessionStoppedError(f"not completed after {config.answer_count} answers")
            drop = self._drops.get(turn)
            self._pause_until(started + interval * (turn - 1 + self._rng.uniform(0.7, 1.0)), drop)
            self._answer(turn, drop)
        result.finished_at = time.time()

    def _pause_until(self, target: float, drop: Drop | None) -> None:
        time.sleep(MIN_PAUSE_SECONDS)
        if drop == Drop.BETWEEN_TURNS:
            time.sleep(max(target - time.monotonic(), 0) / 2)
            self._lose_connection(drop)
            # The client already has the open question, so anything that arrives here is a repeated message.
            self._read_until_quiet()
        time.sleep(max(target - time.monotonic(), 0))

    def _answer(self, turn: int, drop: Drop | None) -> None:
        answer = Answer(turn, str(uuid4()), answer_text(self._config.seed, self.result.number, turn))
        self.result.answers.append(answer)
        if turn == self._config.answer_count:
            # Issue a fresh token while the interview still allows it, before the final reply can complete it.
            self._replay_token = self._issue_token()
        answer.sent_at = time.monotonic()
        self._current_client.send_answer(answer.text, answer.turn_id)
        self._wait_for_reply(answer, answer.sent_at, drop if drop == Drop.DURING_REPLY else None)

    def _wait_for_reply(self, answer: Answer | None, sent_at: float = 0.0, drop: Drop | None = None) -> None:
        """Read until the next interviewer message is complete, then until the server has nothing more to send."""
        retries = 0
        while True:
            try:
                frame, received_at = self._current_client.receive()
            except (ConnectionClosed, TimeoutError) as exc:
                self._recover(exc, answer)
                continue
            if frame["type"] == "error":
                retries += 1
                if retries > MAX_RETRIES_PER_REPLY:
                    raise SessionStoppedError("too many retryable errors for one reply")
                self._retry_after_error(frame, answer)
                continue

            got_reply = self._handle(frame)
            elapsed_ms = (received_at - sent_at) * 1000
            if answer is not None and not answer.disturbed:
                if frame["type"] == "interviewer_message_delta" and answer.first_chunk_ms is None:
                    answer.first_chunk_ms = elapsed_ms
                elif got_reply:
                    answer.completed_ms = elapsed_ms
            if drop is not None and answer is not None and frame["type"] == "interviewer_message_delta":
                answer.disturbed = True
                self._lose_connection(drop)
                drop = None
            elif got_reply:
                self._read_until_quiet()
                return

    def _read_until_quiet(self) -> None:
        """The server handles a ping only after the current reply, so everything before the pong belongs to it."""
        self._current_client.ping()
        while (frame := self._current_client.receive()[0])["type"] != "pong":
            if frame["type"] == "error":
                self._record_error(frame)
            else:
                self._handle(frame)

    def _handle(self, frame: dict[str, Any]) -> bool:
        """Record a frame and return whether it completes an interviewer message."""
        match frame["type"]:
            case "interviewer_message_started":
                self._streamed = ""
            case "interviewer_message_delta":
                self._streamed += frame["delta"]
            case "interviewer_message_completed":
                # The service strips the stored text, but not the parts that it has already sent.
                if self._streamed.strip() not in ("", frame["text"]):
                    self.result.errors.append(f"seq {frame['seq']}: streamed parts differ from the final text")
                self._streamed = ""
                self._deliver(frame, "interviewer")
                return True
            case "transcript_entry":
                self._deliver(frame, frame["role"])
                return frame["role"] == "interviewer"
            case "session_completed":
                if self._is_new(frame):
                    self.result.completion = (frame["event_id"], frame["seq"])
            case _:
                self.result.errors.append(f"unexpected frame {frame['type']}")
        return False

    def _deliver(self, frame: dict[str, Any], role: str) -> None:
        if self._is_new(frame):
            self.result.deliveries.append(_delivery(frame, role))

    def _is_new(self, frame: dict[str, Any]) -> bool:
        if frame["event_id"] in self._known:
            self.result.repeated.append(f"seq {frame['seq']} was delivered again as {frame['type']}")
            return False
        self._known.add(frame["event_id"])
        self._last_event_id = frame["event_id"]
        return True

    def _retry_after_error(self, frame: dict[str, Any], answer: Answer | None) -> None:
        after_reconnect = bool(self.result.drops) and (answer is None or answer.disturbed)
        if frame["code"] == "session_busy" and after_reconnect:
            self.result.busy_after_reconnect += 1
        else:
            self._record_error(frame)
        if not frame["retryable"]:
            raise SessionStoppedError(f"error {frame['code']} cannot be retried")
        time.sleep(RETRY_SECONDS)
        if answer is None:
            self._reconnect()
        else:
            answer.disturbed = True
            self._current_client.send_answer(answer.text, answer.turn_id)

    def _record_error(self, frame: dict[str, Any]) -> None:
        self.result.errors.append(f"server error {frame['code']}: {frame['message']}")

    def _recover(self, exc: Exception, answer: Answer | None) -> None:
        """Reconnect after a failure that the test did not cause."""
        self.result.errors.append(f"connection failed: {type(exc).__name__}: {exc}")
        self._connection_failures += 1
        if self._connection_failures > MAX_CONNECTION_FAILURES:
            raise SessionStoppedError("too many connection failures")
        if answer is not None:
            answer.disturbed = True
        self._current_client.close()
        self._reconnect()

    def _lose_connection(self, drop: Drop) -> None:
        self._current_client.drop()
        self.result.drops.append(drop)
        time.sleep(self._rng.uniform(MIN_PAUSE_SECONDS, MAX_DOWNTIME_SECONDS))
        self._reconnect()

    def _reconnect(self) -> None:
        self._streamed = ""
        self._connect()

    def _connect(self) -> None:
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            try:
                # A token lives for 10 minutes, so every connection asks for a new one, as a reloaded page would.
                token = self._issue_token()
                self._client = LoadClient(token, self._last_event_id)
                self._replay_token = token
                return
            except Exception as exc:
                self.result.errors.append(f"connection attempt {attempt} failed: {type(exc).__name__}: {exc}")
                time.sleep(RETRY_SECONDS)
        raise SessionStoppedError("could not connect")

    def _read_replay(self) -> None:
        """Open a finished interview as a new client, which must get the whole transcript."""
        self._current_client.close()
        assert self._replay_token is not None
        self._client = LoadClient(self._replay_token)
        while (frame := self._client.receive()[0])["type"] == "transcript_entry":
            self.result.replay.append(_delivery(frame, frame["role"]))
        if frame["type"] != "session_completed":
            raise SessionStoppedError(f"replay ended with {frame['type']}")
        self.result.replay_completion = (frame["event_id"], frame["seq"])

    def _wait_for_report(self) -> None:
        assert self.result.finished_at is not None
        deadline = time.monotonic() + REPORT_TIMEOUT_SECONDS
        while not (result := self._interview.read_result())[0]:
            if time.monotonic() > deadline:
                raise SessionStoppedError(f"no report after {REPORT_TIMEOUT_SECONDS:.0f} s")
            time.sleep(REPORT_POLL_SECONDS)
        self.result.report_seconds = time.time() - self.result.finished_at
        if result[1] != (1, 0):
            self.result.errors.append(f"wrong usage of the workspace (used, reserved): {result[1]}")

    @property
    def _current_client(self) -> LoadClient:
        assert self._client is not None
        return self._client


def _delivery(frame: dict[str, Any], role: str) -> Delivery:
    return Delivery(frame["event_id"], frame["seq"], role, frame["text"])


def start_thread(target: Callable[[], None], name: str) -> threading.Thread:
    thread = threading.Thread(target=target, name=name, daemon=True)
    thread.start()
    return thread
