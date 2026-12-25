"""restore.sh must bring the replaced database back after every failure, or say where it is."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
UNCHANGED = "The database is as it was before."


class Stack:
    def __init__(self, directory: Path) -> None:
        self.databases, self.calls = directory / "databases", directory / "calls"
        self.databases.mkdir()
        (self.databases / "app").write_text("original\n")
        (directory / "bin").mkdir()
        stub = shutil.copy(ROOT / "tests/ops/docker_stub.sh", directory / "bin/docker")
        Path(stub).chmod(0o755)
        self.dump = directory / "app.dump"
        self.dump.write_text("copy")
        self.path = f"{directory / 'bin'}{os.pathsep}{os.environ['PATH']}"

    def start(self, *, restore: str = "works", undo: str = "works", migrated: str = "t") -> subprocess.Popen[str]:
        state = {"DATABASES": str(self.databases), "CALLS": str(self.calls)}
        return subprocess.Popen(
            ["bash", str(ROOT / "scripts/ops/restore.sh"), str(self.dump), "--yes"],
            env={**os.environ, "PATH": self.path, **state, "RESTORE": restore, "UNDO": undo, "MIGRATED": migrated},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def run(self, **options: str) -> tuple[int, str]:
        process = self.start(**options)
        output, _ = process.communicate(timeout=30)
        return process.returncode, output

    def content(self) -> dict[str, str]:
        return {item.name: item.read_text().strip() for item in self.databases.iterdir()}


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    return Stack(tmp_path)


def test_restored_copy_takes_the_name_and_the_original_stays(stack: Stack) -> None:
    code, output = stack.run()
    [old] = stack.content().keys() - {"app"}
    assert (code, stack.content()) == (0, {"app": "copy", old: "original"})
    assert old in output and UNCHANGED not in output


@pytest.mark.parametrize("options", [{"restore": "fails"}, {"migrated": "f"}])
def test_failure_brings_the_original_back(stack: Stack, options: dict[str, str]) -> None:
    code, output = stack.run(**options)
    assert (code, stack.content()) == (1, {"app": "original"})
    assert output.count(UNCHANGED) == 1


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_signal_brings_the_original_back_at_once(stack: Stack, number: signal.Signals) -> None:
    process = stack.start(restore="waits")
    deadline = time.monotonic() + 20
    while not Path(f"{stack.calls}.waits").exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    started = time.monotonic()
    process.send_signal(number)
    output, _ = process.communicate(timeout=30)
    assert (process.returncode, stack.content()) == (128 + number, {"app": "original"})
    assert output.count(UNCHANGED) == 1
    assert time.monotonic() - started < 4


def test_failed_return_names_the_database_with_the_original(stack: Stack) -> None:
    code, output = stack.run(restore="fails", undo="fails")
    [old] = [name for name, text in stack.content().items() if text == "original"]
    assert code == 1 and old != "app"
    assert old in output and UNCHANGED not in output


def test_undo_runs_once(stack: Stack) -> None:
    stack.run(restore="fails", undo="fails")
    assert sum("ON_ERROR_STOP" in line for line in stack.calls.read_text().splitlines()) == 3
