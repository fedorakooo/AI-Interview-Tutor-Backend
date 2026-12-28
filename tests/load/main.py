"""Entry point inside the stack. Use scripts/run_load.sh, which starts the stack and calls these commands."""

import json
import os
import platform
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
from api_client import FAKE_LLM_URL, ApiClient

from load.config import LoadConfig, parse_config
from load.evaluation import RunData, count_error_lines, evaluate
from load.fake_llm import configuration
from load.interviews import prepare_interviews
from load.journal import IJournalReader, JournalEvent, PostgresJournalReader
from load.report import render_report
from load.resources import ConnectionSampler, Sample, Series, read_memory
from load.session import Answer, Delivery, InterviewSession, SessionResult, start_thread
from load.write_timing import WriteTimings, measure_writes, read_log

POSTGRES_DATA = Path("/postgres")
OPENING_TIMEOUT_SECONDS = 120
PROGRESS_SECONDS = 30
# Beyond the planned length of a session: slow replies, reconnects, the final replay and the report.
SPARE_SECONDS = 600


def main() -> int:
    command, arguments = sys.argv[1], sys.argv[2:]
    if command == "check":
        print(parse_config(arguments).command())
        return 0
    directory = Path(os.environ["LOAD_RESULT_DIR"])
    if command == "run":
        run_load(parse_config(arguments), directory)
        return 0
    if command == "report":
        return write_report(directory)
    raise SystemExit(f"Unknown command {command}")


def run_load(config: LoadConfig, directory: Path) -> None:
    with httpx.Client(timeout=60, trust_env=False) as http:
        api = ApiClient(http)
        journal = PostgresJournalReader()
        journal.ensure_ready()
        api.call("POST", f"{FAKE_LLM_URL}/configure", json=configuration(config))
        print(f"Preparing {config.sessions} people", flush=True)
        sessions = [
            InterviewSession(config, number, interview)
            for number, interview in enumerate(prepare_interviews(api, config), start=1)
        ]
        with ConnectionSampler() as sampler:
            hold_sessions(config, sessions, journal)
        results = [session.result for session in sessions]
        # The log collector of PostgreSQL writes the last statements with a short delay.
        time.sleep(2)
        raw = {
            "config": asdict(config),
            "machine": describe_machine(),
            "sessions": [asdict(result) for result in results],
            "journals": {
                session_id: [asdict(event) for event in events]
                for session_id, events in journal.read([item.session_id for item in results if item.session_id]).items()
            },
            "llm_calls": api.call("GET", f"{FAKE_LLM_URL}/calls"),
            "llm_unexpected": api.call("GET", f"{FAKE_LLM_URL}/unexpected"),
            "writes": asdict(measure_writes(read_log(POSTGRES_DATA))),
            "connections": {role: [asdict(sample) for sample in samples] for role, samples in sampler.series.items()},
            "sampler_errors": sampler.errors,
        }
    (directory / "raw.json").write_text(json.dumps(raw), encoding="utf-8")


def hold_sessions(config: LoadConfig, sessions: list[InterviewSession], journal: IJournalReader) -> None:
    deadline = time.monotonic() + config.ramp_seconds + config.duration_seconds + SPARE_SECONDS
    first = sessions[0]
    threads = [start_thread(first.run, "session-1")]
    # A service that stores nothing must not cost a run of half an hour.
    first.opened.wait(OPENING_TIMEOUT_SECONDS)
    session_id = first.result.session_id
    if not session_id or not journal.read([session_id])[session_id]:
        problems = "; ".join(first.result.errors) or "see the log of interview-service"
        raise RuntimeError(f"The first session wrote nothing to the journal: {problems}")

    pause = config.ramp_seconds / max(len(sessions) - 1, 1)
    for session in sessions[1:]:
        time.sleep(pause)
        threads.append(start_thread(session.run, f"session-{session.result.number}"))

    while (active := sum(thread.is_alive() for thread in threads)) and time.monotonic() < deadline:
        answers = sum(len(session.result.answers) for session in sessions)
        errors = sum(len(session.result.errors) for session in sessions)
        print(f"{active} sessions active, {answers} answers sent, {errors} errors", flush=True)
        next_report = time.monotonic() + PROGRESS_SECONDS
        while time.monotonic() < next_report and any(thread.is_alive() for thread in threads):
            time.sleep(1)
    for session, thread in zip(sessions, threads, strict=True):
        if thread.is_alive():
            session.result.errors.append("the session was still running at the deadline")


def describe_machine() -> dict[str, str]:
    """Describe the machine of the containers; with Docker Desktop this is its virtual machine."""
    cpu = _first_value(Path("/proc/cpuinfo"), "model name")
    memory_kib = int(_first_value(Path("/proc/meminfo"), "MemTotal").split()[0])
    return {
        "Started at": os.environ.get("LOAD_STARTED_AT", "unknown"),
        "Commit": os.environ.get("LOAD_COMMIT", "unknown"),
        "Host": os.environ.get("LOAD_HOST", "unknown"),
        "Docker": os.environ.get("LOAD_DOCKER", "unknown"),
        "Kernel": platform.release(),
        "CPU": cpu,
        "Logical CPUs": str(os.cpu_count()),
        "Memory, GiB": f"{memory_kib / 2**20:.1f}",
    }


def _first_value(path: Path, key: str) -> str:
    """Return the first value of a "key : value" file. ARM kernels do not report the CPU model."""
    for line in path.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition(":")
        if name.strip() == key:
            return value.strip()
    return "unknown"


def write_report(directory: Path) -> int:
    raw = json.loads((directory / "raw.json").read_text(encoding="utf-8"))
    memory_file = directory / "containers.txt"
    data = RunData(
        config=LoadConfig.from_dict(raw["config"]),
        sessions=[_to_session(item) for item in raw["sessions"]],
        journals={key: [JournalEvent(**event) for event in events] for key, events in raw["journals"].items()},
        llm_calls=raw["llm_calls"],
        llm_unexpected=raw["llm_unexpected"],
        writes=WriteTimings(**raw["writes"]),
        connections=_to_series(raw["connections"]),
        sampler_errors=raw["sampler_errors"],
        memory=read_memory(memory_file) if memory_file.exists() else {},
        service_errors={
            path.stem: count_error_lines(path.read_text(encoding="utf-8", errors="replace").splitlines())
            for path in sorted(directory.glob("*.log"))
        },
    )
    evaluation = evaluate(data)
    report = render_report(data, evaluation, raw["machine"])
    (directory / "report.md").write_text(report, encoding="utf-8")
    print(report)
    return 0 if evaluation.passed else 1


def _to_session(item: dict[str, Any]) -> SessionResult:
    return SessionResult(
        **{
            **item,
            "completion": _to_pair(item["completion"]),
            "replay_completion": _to_pair(item["replay_completion"]),
            "deliveries": [Delivery(**delivery) for delivery in item["deliveries"]],
            "replay": [Delivery(**delivery) for delivery in item["replay"]],
            "answers": [Answer(**answer) for answer in item["answers"]],
        }
    )


def _to_pair(value: list[Any] | None) -> tuple[str, int] | None:
    return (value[0], value[1]) if value else None


def _to_series(raw: dict[str, list[dict[str, float]]]) -> Series:
    return {name: [Sample(**sample) for sample in samples] for name, samples in raw.items()}


if __name__ == "__main__":
    sys.exit(main())
