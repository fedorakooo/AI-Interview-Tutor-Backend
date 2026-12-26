"""Compares the results of a run with the thresholds of step 4.4 of the migration plan."""

import math
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from load.config import LoadConfig
from load.journal import JournalEvent
from load.resources import ALL_ROLES, Sample, Series
from load.session import SessionResult
from load.write_timing import WriteTimings

MAX_WRITE_P95_MS = 50
MAX_OVERHEAD_P95_MS = 300
# The limit of the specification, the same as in the e2e suite.
MAX_REPORT_SECONDS = 60
PLAN_SESSIONS = 20
PLAN_DURATION_SECONDS = 1800

# Growth needs a steady part of the run that is long enough to tell a leak from a warm-up.
MIN_GROWTH_SECONDS = 600
MIN_GROWTH_SAMPLES = 12
MIN_GROWTH_SHARE = 0.1
MIN_GROWTH_MIB = 10
MIN_GROWTH_CONNECTIONS = 1

ERROR_LINE_PATTERN = re.compile(r"^\S+ (?:.* - (?:ERROR|CRITICAL) - |(?:ERROR|CRITICAL):)")


class Verdict(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    # The run is too short for this check by design.
    SKIPPED = "NOT EVALUATED"


@dataclass(frozen=True)
class Criterion:
    name: str
    threshold: str
    measured: str
    verdict: Verdict


@dataclass(frozen=True)
class RunData:
    config: LoadConfig
    sessions: list[SessionResult]
    journals: dict[str, list[JournalEvent]]
    llm_calls: list[dict[str, Any]]
    llm_unexpected: list[str]
    writes: WriteTimings
    connections: Series
    sampler_errors: list[str]
    memory: Series
    service_errors: dict[str, int]


@dataclass(frozen=True)
class Evaluation:
    criteria: list[Criterion]
    overhead_ms: list[float]
    first_chunk_ms: list[float]
    problems: list[str]

    @property
    def passed(self) -> bool:
        return all(criterion.verdict != Verdict.FAILED for criterion in self.criteria)


def percentile(values: Sequence[float], share: float) -> float:
    """Return the nearest-rank percentile, which is always a measured value."""
    return sorted(values)[max(math.ceil(share * len(values)) - 1, 0)]


def count_error_lines(lines: Iterable[str]) -> int:
    return sum(ERROR_LINE_PATTERN.match(line) is not None for line in lines)


def steady_window(sessions: Sequence[SessionResult]) -> tuple[float, float] | None:
    """Return the time in which all sessions were active at once."""
    opened = [session.opened_at for session in sessions if session.opened_at is not None]
    finished = [session.finished_at for session in sessions if session.finished_at is not None]
    if len(opened) < len(sessions) or len(finished) < len(sessions) or max(opened) >= min(finished):
        return None
    return max(opened), min(finished)


def is_growing(samples: Sequence[Sample], min_growth: float) -> bool:
    """Tell whether the median rises in every quarter and the total rise is more than noise."""
    size = len(samples) / 4
    quarters = [
        statistics.median(sample.value for sample in samples[round(size * number) : round(size * (number + 1))])
        for number in range(4)
    ]
    rises = all(before < after for before, after in zip(quarters, quarters[1:], strict=False))
    return rises and quarters[3] - quarters[0] > max(min_growth, quarters[0] * MIN_GROWTH_SHARE)


def compare_with_journal(
    session: SessionResult, events: Sequence[JournalEvent], calls: Sequence[dict[str, Any]]
) -> tuple[list[str], list[str]]:
    """Compare what the client sent and saw with the journal and return the lost and the repeated events."""
    lost: list[str] = []
    repeated = list(session.repeated)
    if [event.seq for event in events] != list(range(1, len(events) + 1)):
        lost.append("the journal has gaps in seq")
    repeated += [f"event {key} is stored twice" for key, count in _repeats(event.event_id for event in events)]

    stored = [(event.event_id, event.seq, _role(event), event.text) for event in events if _role(event) is not None]
    seen = [(item.event_id, item.seq, item.role, item.text) for item in session.deliveries]
    lost += [f"seq {item[1]} was shown to the client but is not in the journal" for item in seen if item not in stored]
    seen_ids = {item[0] for item in seen}
    lost += [
        f"seq {item[1]} is in the journal but never reached the client"
        for item in stored
        if item[2] == "interviewer" and item[0] not in seen_ids
    ]
    if [(item.event_id, item.seq, item.role, item.text) for item in session.replay] != stored:
        lost.append("the transcript for a new client differs from the journal")

    questions = [event for event in events if event.event_type == "interviewer_message"]
    repeated += [f"turn {key} has {count} replies" for key, count in _repeats(event.turn_id for event in questions)]

    completions = [(event.event_id, event.seq) for event in events if event.event_type == "session_completed"]
    if len(completions) > 1:
        repeated.append("the session is completed more than once")
    if completions[:1] != [session.completion] or session.replay_completion != session.completion:
        lost.append("the end of the session differs between the client and the journal")

    answers = [event for event in events if event.event_type == "candidate_message"]
    sent_ids = {answer.turn_id for answer in session.answers}
    repeated += [
        f"seq {event.seq} is an answer that was not sent" for event in answers if event.turn_id not in sent_ids
    ]
    evaluated = 0
    for answer in session.answers:
        copies = [event for event in answers if event.turn_id == answer.turn_id]
        if not copies:
            lost.append(f"the answer of turn {answer.turn} is not stored")
            continue
        if len(copies) > 1:
            repeated.append(f"the answer of turn {answer.turn} is stored {len(copies)} times")
        if copies[0].text != answer.text:
            lost.append(f"the answer of turn {answer.turn} is stored with another text")
        evaluations = [call for call in calls if call["kind"] == "evaluation" and call["turn"] == answer.turn]
        evaluated += bool(evaluations)
        if len(evaluations) > 1:
            repeated.append(f"the answer of turn {answer.turn} was evaluated {len(evaluations)} times")
        evidence = sum(event.answer_seq == copies[0].seq for event in events if event.answer_seq is not None)
        expected = int(any(call["evidence"] for call in evaluations))
        if evidence < expected:
            lost.append(f"the evidence of turn {answer.turn} is not stored")
        elif evidence > expected:
            repeated.append(f"the evidence of turn {answer.turn} is stored {evidence} times")
    coverage = sum(event.event_type == "focus_coverage_changed" for event in events)
    if coverage < evaluated:
        lost.append(f"{evaluated - coverage} changes of the topic coverage are not stored")
    elif coverage > evaluated:
        repeated.append(f"{coverage - evaluated} changes of the topic coverage are stored again")
    return lost, repeated


def _role(event: JournalEvent) -> str | None:
    return {"interviewer_message": "interviewer", "candidate_message": "candidate"}.get(event.event_type)


def _repeats(keys: Iterable[str | None]) -> list[tuple[str | None, int]]:
    return [(key, count) for key, count in Counter(keys).items() if count > 1]


def service_overhead(session: SessionResult, calls: Sequence[dict[str, Any]]) -> tuple[list[float], list[float]]:
    """Return the time to the first chunk of every undisturbed reply, without and with the time of the LLM.

    The time of the LLM is the union of its calls for the turn, so parallel calls would not be subtracted twice.
    """
    overhead: list[float] = []
    first_chunk: list[float] = []
    for answer in session.answers:
        turn_calls = [call for call in calls if call["turn"] == answer.turn]
        reply = next((call for call in turn_calls if call["kind"] == "reply" and call["first_output"]), None)
        if answer.first_chunk_ms is None or reply is None:
            continue
        spans = [
            (call["started"], min(call["first_output"], reply["first_output"]))
            for call in turn_calls
            if call["first_output"] and call["started"] <= reply["started"]
        ]
        first_chunk.append(answer.first_chunk_ms)
        overhead.append(answer.first_chunk_ms - _union_seconds(spans) * 1000)
    return overhead, first_chunk


def _union_seconds(spans: Iterable[tuple[float, float]]) -> float:
    total, end = 0.0, -math.inf
    for start, finish in sorted(spans):
        total += max(finish - max(start, end), 0)
        end = max(end, finish)
    return total


def evaluate(data: RunData) -> Evaluation:
    lost: list[str] = []
    repeated: list[str] = []
    errors: list[str] = []
    overhead: list[float] = []
    first_chunk: list[float] = []
    for session in data.sessions:
        calls = [call for call in data.llm_calls if call["session"] == session.number]
        session_lost, session_repeated = compare_with_journal(session, data.journals.get(session.session_id, []), calls)
        label = f"session {session.number}: "
        lost += [label + item for item in session_lost]
        repeated += [label + item for item in session_repeated]
        errors += [label + item for item in session.errors]
        session_overhead, session_first_chunk = service_overhead(session, calls)
        overhead += session_overhead
        first_chunk += session_first_chunk
    errors += [f"fake LLM: {item}" for item in data.llm_unexpected]
    errors += [f"{name}: {count} error lines in the log" for name, count in data.service_errors.items() if count]
    if not data.service_errors:
        errors.append("the logs of the services were not collected")

    completed = sum(session.completion is not None for session in data.sessions)
    planned = sum(session.planned_drops for session in data.sessions)
    dropped = sum(len(session.drops) for session in data.sessions)
    total = data.config.sessions
    criteria = [
        _check("Sessions completed", str(total), str(completed), completed == total),
        _check("Planned disconnects that happened", str(planned), str(dropped), dropped == planned),
        _check("Lost events", "0", str(len(lost)), not lost),
        _check("Repeated events", "0", str(len(repeated)), not repeated),
        _check("Application errors", "0", str(len(errors)), not errors),
        _check_writes(data.writes),
        _check_p95("Service overhead before the first reply chunk, p95", overhead, MAX_OVERHEAD_P95_MS),
        _check_reports(data),
        *_check_growth(data),
    ]
    problems = [
        *(f"lost: {item}" for item in lost),
        *(f"repeated: {item}" for item in repeated),
        *(f"error: {item}" for item in errors),
        *(f"connection sampler: {item}" for item in data.sampler_errors),
    ]
    return Evaluation(criteria, overhead, first_chunk, problems)


def _check(name: str, threshold: str, measured: str, passed: bool) -> Criterion:
    return Criterion(name, threshold, measured, Verdict.PASSED if passed else Verdict.FAILED)


def _check_p95(name: str, values: Sequence[float], limit: float) -> Criterion:
    if not values:
        return _check(name, f"<= {limit} ms", "no samples", False)
    p95 = percentile(values, 0.95)
    return _check(name, f"<= {limit} ms", f"{p95:.1f} ms ({len(values)} samples)", p95 <= limit)


def _check_reports(data: RunData) -> Criterion:
    seconds = [session.report_seconds for session in data.sessions if session.report_seconds is not None]
    in_time = sum(value <= MAX_REPORT_SECONDS for value in seconds)
    total = data.config.sessions
    measured = f"{in_time} of {total}" + (f", the slowest {max(seconds):.1f} s" if seconds else "")
    return _check("Reports ready after the interview", f"all in {MAX_REPORT_SECONDS} s", measured, in_time == total)


def _check_writes(writes: WriteTimings) -> Criterion:
    name = "Event write (database transaction), p95"
    if writes.without_transaction:
        measured = f"unknown: {writes.without_transaction} inserts outside a transaction block"
        return _check(name, f"<= {MAX_WRITE_P95_MS} ms", measured, False)
    return _check_p95(name, writes.transaction_ms, MAX_WRITE_P95_MS)


def _check_growth(data: RunData) -> list[Criterion]:
    window = steady_window(data.sessions)
    return [
        _check_series(
            "Memory of interview-service", data.memory.get("interview-service"), window, MIN_GROWTH_MIB, "MiB"
        ),
        _check_series(
            "Database connections of interview_app",
            data.connections.get("interview_app"),
            window,
            MIN_GROWTH_CONNECTIONS,
            "",
        ),
        _check_series(
            "Database connections of all roles", data.connections.get(ALL_ROLES), window, MIN_GROWTH_CONNECTIONS, ""
        ),
    ]


def _check_series(
    name: str, samples: Sequence[Sample] | None, window: tuple[float, float] | None, min_growth: float, unit: str
) -> Criterion:
    threshold = "no steady growth"
    if window is None or not samples:
        return _check(name, threshold, "no samples while all sessions were active", False)
    if window[1] - window[0] < MIN_GROWTH_SECONDS:
        measured = f"needs {MIN_GROWTH_SECONDS} s with all sessions active, had {window[1] - window[0]:.0f} s"
        return Criterion(name, threshold, measured, Verdict.SKIPPED)
    steady = [sample for sample in samples if window[0] <= sample.at <= window[1]]
    if len(steady) < MIN_GROWTH_SAMPLES:
        return _check(name, threshold, f"only {len(steady)} samples", False)
    measured = f"{steady[0].value:.0f} -> {steady[-1].value:.0f} {unit}".rstrip()
    return _check(name, threshold, measured, not is_growing(steady, min_growth))
