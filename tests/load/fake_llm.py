"""The fake LLM of the e2e suite with seeded latency, paced streaming and a record of the time of every call.

It listens before the parameters of a run are known, so the runner sends them to POST /configure.
"""

import json
import random
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from http.server import ThreadingHTTPServer
from io import BufferedIOBase
from typing import Any

from fakes import llm_server
from fakes.llm_server import LlmHandler, UnexpectedRequestError, output_schema, response_object, text_output

from load.config import LATENCY_FIELDS, PRESETS, Latency, LoadConfig
from load.dialogue import last_answer, question_text

FOCUS_PATTERN = re.compile(r"Target focus id: ([a-z0-9][a-z0-9_-]*)")
# The data of a report is JSON inside of the JSON of the request, so its quotation marks are escaped.
TOPIC_ID_PATTERN = re.compile(r"topic_id\W+([a-z0-9][a-z0-9_-]*)")
EVIDENCE_SHARE = 0.8
DELTA_EVENT = b"event: response.output_text.delta\n"


@dataclass
class Call:
    """One model call. Times are seconds of the monotonic clock of this process."""

    kind: str
    session: int | None
    turn: int | None
    started: float
    # The end of an evaluation, or the moment when the first text of a reply was sent.
    first_output: float | None = None
    evidence: bool = False


class State:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._occurrences: Counter[tuple[str, int | None, int | None]] = Counter()
        self._calls: list[Call] = []
        self.config = PRESETS["smoke"]

    def configure(self, seed: int, latencies: dict[str, Latency]) -> None:
        with self._lock:
            self.config = replace(self.config, seed=seed, **latencies)  # type: ignore[arg-type]
            self._occurrences.clear()
            self._calls.clear()

    def start_call(self, call: Call) -> random.Random:
        """Record the call and return its random source, which does not depend on the order of other sessions."""
        key = (call.kind, call.session, call.turn)
        with self._lock:
            self._calls.append(call)
            self._occurrences[key] += 1
            return random.Random(f"{self.config.seed}:{key}:{self._occurrences[key]}")

    def calls(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(call) for call in self._calls]


STATE = State()


class PacedWriter:
    """Delays the text deltas that the e2e server writes and reports when the first one is sent."""

    def __init__(
        self, target: BufferedIOBase, first_at: float, next_delay: Callable[[], float], on_first: Callable[[], None]
    ) -> None:
        self._target = target
        self._first_at = first_at
        self._next_delay = next_delay
        self._on_first = on_first
        self._started = False

    def write(self, data: bytes) -> None:
        is_delta = data.startswith(DELTA_EVENT)
        if is_delta:
            time.sleep(self._next_delay() if self._started else max(self._first_at - time.monotonic(), 0))
        self._target.write(data)
        if is_delta and not self._started:
            self._started = True
            self._on_first()

    def flush(self) -> None:
        self._target.flush()


class LoadLlmHandler(LlmHandler):
    # Otherwise a response body can wait for the acknowledgement of its headers.
    disable_nagle_algorithm = True

    def do_GET(self) -> None:
        if self.path == "/calls":
            self.send_json(STATE.calls())
        else:
            super().do_GET()

    def do_POST(self) -> None:
        self._started = time.monotonic()
        if self.path == "/configure":
            body = json.loads(self.read_body())
            STATE.configure(body["seed"], {name: Latency(**body[name]) for name in LATENCY_FIELDS})
            self.send_json({"status": "ok"})
            return
        try:
            super().do_POST()
        except ConnectionError:
            # The interview service drops its model call when the candidate disconnects.
            self.close_connection = True

    def _response(self, body: dict, prompt: str) -> None:
        tools = body.get("tools") or []
        fields = (output_schema(body) or {}).get("properties", {})
        if body.get("stream") and not tools:
            self._reply(body, prompt)
        elif "answer_was_complete" in fields:
            self._evaluation(body, prompt)
        elif "topic_texts" in fields:
            self._report(body, prompt)
        else:
            super()._response(body, prompt)

    def _reply(self, body: dict, prompt: str) -> None:
        answer = last_answer(prompt)
        session, turn = answer[:2] if answer else (None, None)
        call = Call("reply", session, turn, self._started)
        rng = STATE.start_call(call)
        config = STATE.config

        def record_first_output() -> None:
            call.first_output = time.monotonic()

        target = self.wfile
        self.wfile = PacedWriter(  # type: ignore[assignment]
            target,
            self._started + config.first_token_latency.sample(rng),
            lambda: config.token_interval.sample(rng),
            record_first_output,
        )
        try:
            self._stream_text(body, question_text(rng))
        finally:
            self.wfile = target

    def _evaluation(self, body: dict, prompt: str) -> None:
        answer, focus = last_answer(prompt), FOCUS_PATTERN.search(prompt)
        if answer is None or focus is None:
            raise UnexpectedRequestError("evaluation without a marked answer or a target focus id")
        session, turn, quote = answer
        call = Call("evaluation", session, turn, self._started)
        rng = STATE.start_call(call)
        config = STATE.config
        call.evidence = random.Random(f"{config.seed}:evidence:{session}:{turn}").random() < EVIDENCE_SHARE
        evidence = {
            "focus_id": focus[1],
            "level": "adequate",
            "matched_signals": [],
            "quotes": [quote],
            "reasoning": "Describes a decision and how it was checked.",
        }
        result = {
            "answer_was_complete": call.evidence,
            "evidence": [evidence] if call.evidence else [],
            "covered_must_cover": [],
        }
        time.sleep(max(self._started + config.evaluation_latency.sample(rng) - time.monotonic(), 0))
        self.send_json(response_object(body, [text_output(json.dumps(result))]))
        call.first_output = time.monotonic()

    def _report(self, body: dict, prompt: str) -> None:
        call = Call("report", None, None, self._started)
        rng = STATE.start_call(call)
        texts = {"explanation": "The answers name decisions and checks.", "improvement": "Compare more alternatives."}
        result = {
            "summary": "Explains decisions with examples from the work.",
            # The same topic can be named more than once in the data of the report.
            "topic_texts": [{"topic_id": item, **texts} for item in dict.fromkeys(TOPIC_ID_PATTERN.findall(prompt))],
        }
        time.sleep(max(self._started + STATE.config.report_latency.sample(rng) - time.monotonic(), 0))
        self.send_json(response_object(body, [text_output(json.dumps(result))]))
        call.first_output = time.monotonic()


class LoadServer(ThreadingHTTPServer):
    daemon_threads = True
    # The default backlog of 5 would drop connections when many sessions answer at once.
    request_queue_size = 256


def configuration(config: LoadConfig) -> dict[str, Any]:
    """Return the body of POST /configure."""
    return {"seed": config.seed, **{name: asdict(getattr(config, name)) for name in LATENCY_FIELDS}}


if __name__ == "__main__":
    # PacedWriter sets the pace instead.
    llm_server.DELTA_DELAY_SECONDS = 0
    LoadServer(("0.0.0.0", 8080), LoadLlmHandler).serve_forever()
