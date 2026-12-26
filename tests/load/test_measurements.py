import json
from dataclasses import replace
from pathlib import Path

import pytest

from load.config import PRESETS, LoadConfig, parse_config
from load.dialogue import answer_text, last_answer
from load.evaluation import (
    RunData,
    Verdict,
    compare_with_journal,
    count_error_lines,
    evaluate,
    is_growing,
    percentile,
    service_overhead,
)
from load.fake_llm import TOPIC_ID_PATTERN
from load.interviews import build_template
from load.journal import JournalEvent
from load.resources import Sample, read_memory
from load.session import Answer, Delivery, SessionResult, plan_drops
from load.write_timing import WriteTimings, measure_writes, read_log

INSERT = "INSERT INTO interview.session_events (session_id, seq) VALUES ($1, $2)"


def write_log(directory: Path, *lines: tuple[str, str]) -> None:
    (directory / "log").mkdir()
    records = [
        {"timestamp": f"2026-01-01 10:00:00.{time} UTC", "user": "interview_app", "session_id": "a", "message": message}
        for time, message in lines
    ]
    (directory / "log/postgresql.json").write_text("\n".join(json.dumps(record) for record in records))


def test_write_lasts_from_begin_to_commit(tmp_path: Path) -> None:
    write_log(
        tmp_path,
        ("100", "duration: 1.000 ms  statement: BEGIN;"),
        ("103", f"duration: 0.500 ms  parse __asyncpg_stmt_1__: {INSERT}"),
        ("105", f"duration: 2.000 ms  execute __asyncpg_stmt_1__: {INSERT}"),
        ("112", "duration: 4.000 ms  statement: COMMIT;"),
        ("200", "duration: 1.000 ms  statement: BEGIN;"),
        ("210", "duration: 1.000 ms  execute __asyncpg_stmt_2__: SELECT * FROM interview.session_events"),
        ("220", "duration: 1.000 ms  statement: COMMIT;"),
    )
    timings = measure_writes(read_log(tmp_path))
    assert timings.transaction_ms == pytest.approx([13])
    assert timings.server_ms == pytest.approx([7.5])
    assert (timings.rolled_back, timings.without_transaction) == (0, 0)


def test_insert_without_a_transaction_is_reported(tmp_path: Path) -> None:
    write_log(tmp_path, ("100", f"duration: 1.000 ms  execute <unnamed>: {INSERT}"))
    timings = measure_writes(read_log(tmp_path))
    assert (timings.transaction_ms, timings.without_transaction) == ([], 1)


def interview() -> tuple[SessionResult, list[JournalEvent], list[dict]]:
    question, answer = ("q", 2, "interviewer", "Question"), ("a", 3, "candidate", "Answer")
    closing = ("c", 6, "interviewer", "Goodbye")
    session = SessionResult(
        number=1,
        session_id="s",
        completion=("end", 7),
        replay_completion=("end", 7),
        deliveries=[Delivery(*question), Delivery(*closing)],
        replay=[Delivery(*question), Delivery(*answer), Delivery(*closing)],
        answers=[Answer(turn=1, turn_id="t1", text="Answer", first_chunk_ms=3200)],
    )
    events = [
        JournalEvent(1, "start", "session_started"),
        JournalEvent(2, "q", "interviewer_message", "Question", "t0"),
        JournalEvent(3, "a", "candidate_message", "Answer", "t1"),
        JournalEvent(4, "e", "evidence_recorded", answer_seq=3),
        JournalEvent(5, "f", "focus_coverage_changed"),
        JournalEvent(6, "c", "interviewer_message", "Goodbye", "t1"),
        JournalEvent(7, "end", "session_completed"),
    ]
    calls = [
        {"kind": "evaluation", "session": 1, "turn": 1, "started": 10.0, "first_output": 12.0, "evidence": True},
        {"kind": "reply", "session": 1, "turn": 1, "started": 12.1, "first_output": 13.1, "evidence": False},
    ]
    return session, events, calls


def test_complete_journal_has_no_problems() -> None:
    assert compare_with_journal(*interview()) == ([], [])


@pytest.mark.parametrize("missing", range(7))
def test_every_lost_event_is_found(missing: int) -> None:
    session, events, calls = interview()
    del events[missing]
    lost, _ = compare_with_journal(session, events, calls)
    assert lost


def test_second_reply_and_second_evaluation_are_repeated() -> None:
    session, events, calls = interview()
    events[1] = replace(events[1], turn_id="t1")
    _, repeated = compare_with_journal(session, events, [calls[0], *calls])
    assert len(repeated) == 2


def test_overhead_excludes_the_time_of_the_llm() -> None:
    session, _, calls = interview()
    overhead, first_chunk = service_overhead(session, calls)
    assert overhead == pytest.approx([200])
    assert first_chunk == [3200]


@pytest.mark.parametrize(
    ("seconds", "verdict"),
    [([12.0, 59.9], Verdict.PASSED), ([12.0, 60.1], Verdict.FAILED), ([12.0, None], Verdict.FAILED)],
)
def test_every_interview_needs_a_report_in_time(seconds: list[float | None], verdict: Verdict) -> None:
    session, events, calls = interview()
    sessions = [replace(session, number=number, report_seconds=value) for number, value in enumerate(seconds, start=1)]
    data = RunData(
        config=replace(PRESETS["smoke"], sessions=len(sessions)),
        sessions=sessions,
        journals={"s": events},
        llm_calls=calls,
        llm_unexpected=[],
        writes=WriteTimings([1.0]),
        connections={},
        sampler_errors=[],
        memory={},
        service_errors={"interview-service": 0},
    )
    [reports] = [item for item in evaluate(data).criteria if item.name.startswith("Reports")]
    assert reports.verdict == verdict


def test_topics_of_a_report_are_found_in_an_escaped_request() -> None:
    report = json.dumps({"topics": [{"topic_id": "topic-1"}, {"topic_id": "topic-2"}]})
    assert TOPIC_ID_PATTERN.findall(json.dumps({"input": report})) == ["topic-1", "topic-2"]


def test_growth_needs_a_rise_in_every_quarter() -> None:
    def samples(*values: float) -> list[Sample]:
        return [Sample(at, value) for at, value in enumerate(value for value in values for _ in range(5))]

    assert is_growing(samples(100, 120, 140, 160), min_growth=10)
    assert not is_growing(samples(100, 160, 160, 160), min_growth=10)
    assert not is_growing(samples(100, 101, 102, 103), min_growth=10)


def test_percentile_is_a_measured_value() -> None:
    assert percentile(list(range(1, 101)), 0.95) == 95
    assert percentile([7], 0.95) == 7


def test_error_lines_of_both_log_formats_are_counted() -> None:
    lines = [
        "2026-01-01T10:00:00Z 2026-01-01 10:00:00 - src.app - ERROR - Failed",
        "2026-01-01T10:00:00Z ERROR:    Exception in ASGI application",
        "2026-01-01T10:00:00Z 2026-01-01 10:00:00 - src.app - INFO - error=None",
    ]
    assert count_error_lines(lines) == 2


def test_memory_is_read_in_mebibytes(tmp_path: Path) -> None:
    path = tmp_path / "containers.txt"
    path.write_text("100|ait-load-interview-service-1|1.5GiB / 8GiB|2.00%\nbroken line\n")
    assert read_memory(path) == {"interview-service": [Sample(100, 1536)]}


def test_command_repeats_the_run() -> None:
    config = parse_config(["--preset", "full", "--seed", "7", "--first-token-latency", "1:2"])
    assert parse_config(config.command().split()[2:]) == config


@pytest.mark.parametrize(("preset", "expected"), [("full", 2), ("acceptance", 2), ("headroom", 5), ("smoke", 1)])
def test_one_session_in_ten_disconnects(preset: str, expected: int) -> None:
    config: LoadConfig = PRESETS[preset]
    plans = [plan_drops(config, number) for number in range(1, config.sessions + 1)]
    assert sum(bool(plan) for plan in plans) == expected
    assert all(turn < config.answer_count for plan in plans for turn in plan)


@pytest.mark.parametrize("preset", PRESETS)
def test_a_preset_asks_enough_questions_for_the_required_topics(preset: str) -> None:
    """Platform Core refuses a template whose required evidence needs more answers than it has questions."""
    template = build_template(PRESETS[preset])
    required = sum(topic["min_evidence"] for topic in template["topics"] if topic["required"])
    assert template["question_count"] >= required


def test_newest_answer_is_found_in_an_escaped_prompt() -> None:
    prompt = json.dumps({"input": "\n".join(answer_text(1, 3, turn) for turn in (4, 5))})
    found = last_answer(prompt)
    assert found is not None
    assert found[:2] == (3, 5)
    assert found[2] in answer_text(1, 3, 5)
