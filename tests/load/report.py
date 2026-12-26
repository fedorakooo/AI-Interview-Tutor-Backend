import statistics
from collections.abc import Sequence

from load.config import LoadConfig
from load.evaluation import PLAN_DURATION_SECONDS, PLAN_SESSIONS, Evaluation, RunData, percentile
from load.resources import SAMPLE_SECONDS, Series

MAX_PROBLEMS = 50


def render_report(data: RunData, evaluation: Evaluation, machine: dict[str, str]) -> str:
    config = data.config
    sections = [
        f"# Load test: {config.sessions} sessions of {config.duration_seconds / 60:g} min",
        f"**Result: {'PASSED' if evaluation.passed else 'FAILED'}**",
        _scope(config),
        "## Thresholds",
        _table(
            ("Check", "Threshold", "Measured", "Result"),
            [(item.name, item.threshold, item.measured, item.verdict) for item in evaluation.criteria],
        ),
        "## Latency, ms",
        _table(("Measure", "Samples", "p50", "p95", "p99", "Max"), _latencies(data, evaluation)),
        "## Sessions",
        _table(("Measure", "Value"), _sessions(data)),
        "## Database connections",
        _series(data.connections),
        "## Memory of the containers, MiB",
        _series(data.memory),
        "## Machine",
        _table(("Property", "Value"), list(machine.items())),
        "## Repeat",
        f"```bash\n{config.command()}\n```",
        "The seed fixes texts, LLM delays, pauses and disconnects. The times that the services need still vary.",
        "## How it is measured",
        _method(config),
    ]
    if evaluation.problems:
        shown = [f"- {problem}" for problem in evaluation.problems[:MAX_PROBLEMS]]
        hidden = len(evaluation.problems) - len(shown)
        sections += ["## Problems", "\n".join([*shown, *([f"- and {hidden} more, see raw.json"] if hidden else [])])]
    return "\n\n".join(sections) + "\n"


def _scope(config: LoadConfig) -> str:
    if config.sessions >= PLAN_SESSIONS and config.duration_seconds >= PLAN_DURATION_SECONDS:
        return "The run has the size that step 4.4 of the migration plan asks for."
    return (
        f"The run is smaller than the {PLAN_SESSIONS} sessions of {PLAN_DURATION_SECONDS // 60} min in step 4.4 of the"
        " migration plan, so it does not prove the acceptance criteria of that step."
    )


def _latencies(data: RunData, evaluation: Evaluation) -> list[tuple[str, ...]]:
    answers = [answer for session in data.sessions for answer in session.answers]
    measures: list[tuple[str, Sequence[float]]] = [
        ("Event write: BEGIN to COMMIT", data.writes.transaction_ms),
        ("Event write: work of the server only", data.writes.server_ms),
        ("Service overhead before the first reply chunk", evaluation.overhead_ms),
        ("First reply chunk, with the LLM", evaluation.first_chunk_ms),
        (
            "Creation of a session by Platform Core",
            [item.creation_ms for item in data.sessions if item.creation_ms is not None],
        ),
        (
            "Report, from the end of the interview",
            [item.report_seconds * 1000 for item in data.sessions if item.report_seconds is not None],
        ),
        ("Complete reply, with the LLM", [item.completed_ms for item in answers if item.completed_ms is not None]),
    ]
    return [
        (
            (name, str(len(values)), *(f"{percentile(values, share):.1f}" for share in (0.5, 0.95, 0.99, 1)))
            if values
            else (name, "0", "-", "-", "-", "-")
        )
        for name, values in measures
    ]


def _sessions(data: RunData) -> list[tuple[str, ...]]:
    lengths = [
        item.finished_at - item.opened_at
        for item in data.sessions
        if item.finished_at is not None and item.opened_at is not None
    ]
    events = sum(len(events) for events in data.journals.values())
    return [
        ("Completed", f"{len(lengths)} of {data.config.sessions}"),
        ("Median length, min", f"{statistics.median(lengths) / 60:.1f}" if lengths else "-"),
        ("Answers sent", str(sum(len(item.answers) for item in data.sessions))),
        ("Events in the journal", str(events)),
        ("Transactions that wrote events", str(len(data.writes.transaction_ms))),
        ("Write transactions rolled back", str(data.writes.rolled_back)),
        ("Sessions with disconnects", str(sum(bool(item.drops) for item in data.sessions))),
        ("Disconnects", str(sum(len(item.drops) for item in data.sessions))),
        ("Retries after session_busy on reconnect", str(sum(item.busy_after_reconnect for item in data.sessions))),
    ]


def _series(series: Series) -> str:
    rows = [
        (name, *(f"{value:.0f}" for value in (values[0], statistics.median(values), max(values), values[-1])))
        for name, samples in sorted(series.items())
        if (values := [sample.value for sample in samples])
    ]
    return _table(("Name", "First", "Median", "Max", "Last"), rows) if rows else "No samples."


def _method(config: LoadConfig) -> str:
    return "\n".join(
        (
            "- **Event write.** The statement log of PostgreSQL: the time from the start of `BEGIN` to the end of"
            " `COMMIT` of every transaction that inserts into `interview.session_events`. It includes the flush of the"
            " WAL and the round trips inside the transaction. It does not include the wait for a connection of the"
            " pool. The log has a resolution of 1 ms, and writing it adds a little work to every statement.",
            "- **Service overhead.** The time from the answer to the first `interviewer_message_delta` at the client,"
            " minus the time that the fake LLM spent on the evaluation and on the first text. It includes the network,"
            " the event writes, the model SDK and the client itself. The opening message and replies after a disconnect"
            " are not counted.",
            "- **Lost and repeated events.** Every message that the client sent or received is compared with the"
            " journal, and so are the evidence of every answer and the transcript that a new client gets at the end.",
            "- **Growth.** A series grows steadily when its median rises in every quarter of the time in which all"
            " sessions were active, and the total rise is above 10 % and a small absolute limit. Only the checks in the"
            " table of thresholds decide the result; the other containers are listed for information.",
            f"- **Samples.** Database connections every {SAMPLE_SECONDS:g} s, memory from `docker stats` about every"
            " 7 s.",
            f"- **Fake LLM.** Log-normal delays as median:p95 in seconds: evaluation {config.evaluation_latency}, first"
            f" text {config.first_token_latency}, between parts {config.token_interval},"
            f" texts of a report {config.report_latency}. They are assumptions and not measurements of a provider.",
            "- **Report.** The time from the end of the interview at the client until the API of Platform Core returns"
            " the finished report. It includes the fake LLM and up to 0.5 s between two requests of the client.",
            "- **Not covered.** The interviews have no CV. The client, the stack and the fake LLM share one machine.",
        )
    )


def _table(header: tuple[str, ...], rows: Sequence[Sequence[str]]) -> str:
    lines = [header, tuple("---" for _ in header), *rows]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)
