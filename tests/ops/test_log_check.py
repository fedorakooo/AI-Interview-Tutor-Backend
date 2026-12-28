"""The log check of the e2e run must find every kind of secret and stay quiet about ordinary lines."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/e2e"))

from log_check import find_secrets, split_by_service  # noqa: E402

KNOWN = {"text of an interview": ["Пишу на Python три года."], "password": ["E2e-Passw0rd"]}


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("token eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln", "JWT"),
        ("Authorization: Bearer abcdef123456", "bearer token"),
        ("GET /verify-email?token=abc HTTP/1.1", "token in a link"),
        ("POST /api/v1/workspace-invitations/Ab1defghijklmnopqrstuvwxyz0123456789-_ABCDE/accept", "random token"),
        ("-----BEGIN PRIVATE KEY-----", "private key"),
        ("connect to amqp://guest:secret@rabbitmq:5672", "password in a URL"),
        ("DETAIL:  Key (email)=(robin@example.com) already exists.", "email address"),
        ("answer=Пишу на Python три года.", "text of an interview"),
        (json.dumps({"text": "Пишу на Python три года."}), "text of an interview"),
        ("password=E2e-Passw0rd", "password"),
    ],
)
def test_secret_is_found(line: str, kind: str) -> None:
    assert find_secrets(["2026-01-01 - app - INFO - ready", line], KNOWN) == [(2, kind)]


@pytest.mark.parametrize(
    "line",
    [
        "2026-01-01 10:00:00 - platform_core - INFO - Report finished id=6f1c0a4e-1111-4222-8333-444455556666",
        'INFO:     172.18.0.9:41234 - "GET /internal/sessions/6f1c0a4e-1111-4222-8333-444455556666 HTTP/1.1" 200',
        "INFO  [alembic.runtime.migration] Running upgrade a4c6e8b0d2f5 -> c8e0a2b4d6f7, Protect the data",
        "bearer token is missing",
    ],
)
def test_ordinary_line_is_not_a_finding(line: str) -> None:
    assert find_secrets([line], KNOWN) == []


def test_lines_belong_to_their_service() -> None:
    output = ["platform-core-1  | first", "a warning of Compose", "platform-core-1  | a | b", "redis-1  | ready"]
    assert split_by_service(output, ["platform-core", "redis", "postgres"]) == {
        "platform-core": [" first", " a | b"],
        "redis": [" ready"],
        "postgres": [],
    }


@pytest.mark.parametrize("arguments", [["--stop"], ["--check-outage"], ["--runs", "0"]])
def test_wrong_options_of_the_run_are_refused(arguments: list[str]) -> None:
    result = subprocess.run(["bash", str(ROOT / "scripts/run_e2e.sh"), *arguments], capture_output=True, timeout=30)
    assert result.returncode != 0
