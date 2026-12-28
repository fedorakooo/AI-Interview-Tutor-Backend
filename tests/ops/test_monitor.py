"""monitor.sh must end with an error and an ALERT line for everything that a person has to look at."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APPLICATIONS = (
    "platform-core",
    "interview-service",
    "analyze-service",
    "ai-processing-service",
    "notification-service",
)


class Stand:
    """A healthy stack. A test breaks one part of it."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.containers = {name: "Up 2 hours (healthy)" for name in (*APPLICATIONS, "postgres", "redis", "rabbitmq")}
        self.containers["interview-migrations"] = "Exited (0) 2 hours ago"
        self.queues = ["send-email-requested 0 1", "send-email-requested.retry.1 2 0", "send-email-requested.dlq 0 0"]
        self.outbox = ["outbox_messages 0 0", "interview.outbox_messages 4 119"]
        self.late = 0
        self.logs = {"platform-core": "2026-01-01 10:00:00,000 - platform_core - INFO - Report finished"}

    def check(self, **environment: str) -> tuple[int, list[str]]:
        """Return the exit code and the alerts."""
        (self.directory / "bin").mkdir()
        stub = shutil.copy(ROOT / "tests/ops/monitor_docker_stub.sh", self.directory / "bin/docker")
        Path(stub).chmod(0o755)
        states = [f"{name}|{status}" for name, status in self.containers.items()]
        files = {"containers": states, "queues": self.queues, "outbox": self.outbox, "late": [str(self.late)]}
        files |= {f"{name}.log": [text] for name, text in self.logs.items()}
        for name, lines in files.items():
            (self.directory / name).write_text("\n".join(lines) + "\n")
        path = f"{self.directory / 'bin'}{os.pathsep}{os.environ['PATH']}"
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/ops/monitor.sh")],
            env={**os.environ, "PATH": path, "STAND": str(self.directory), **environment},
            capture_output=True,
            text=True,
            timeout=30,
        )
        alerts = [line for line in result.stdout.splitlines() if line.startswith("ALERT")]
        return result.returncode, alerts


@pytest.fixture
def stand(tmp_path: Path) -> Stand:
    return Stand(tmp_path)


def test_healthy_stack_is_quiet(stand: Stand) -> None:
    assert stand.check() == (0, [])


def test_message_in_a_dead_letter_queue_is_an_alert(stand: Stand) -> None:
    stand.queues[2] = "send-email-requested.dlq 1 0"
    assert stand.check() == (1, ["ALERT messages in the dead letter queues: send-email-requested.dlq 1"])


def test_message_that_somebody_took_out_of_the_queue_stays_an_alert(stand: Stand) -> None:
    stand.logs["notification-service"] = "2026-01-01 10:00:00,000 - contracts - ERROR - DLQ_ALERT queue=x.dlq"
    assert stand.check() == (1, ["ALERT notification-service moved a message to a dead letter queue"])


@pytest.mark.parametrize("status", ["Exited (0) 1 minute ago", "Exited (137) 1 minute ago", None])
@pytest.mark.parametrize("service", [*APPLICATIONS, "redis"])
def test_stopped_service_is_an_alert(stand: Stand, service: str, status: str | None) -> None:
    if status is None:
        del stand.containers[service]
    else:
        stand.containers[service] = status
    code, alerts = stand.check()
    assert code == 1 and f"ALERT {service} does not run" in alerts


@pytest.mark.parametrize("status", ["Up 5 minutes (unhealthy)", "Restarting (1) 3 seconds ago", "Up 1 hour (Paused)"])
def test_broken_container_is_an_alert(stand: Stand, status: str) -> None:
    stand.containers["platform-core"] = status
    code, alerts = stand.check()
    assert code == 1 and f"ALERT platform-core {status}" in alerts


def test_failed_migration_is_an_alert(stand: Stand) -> None:
    stand.containers["interview-migrations"] = "Exited (1) 2 hours ago"
    assert stand.check() == (1, ["ALERT interview-migrations Exited (1) 2 hours ago"])


@pytest.mark.parametrize(
    ("service", "alert"),
    [
        ("rabbitmq", "ALERT the queues cannot be read"),
        ("postgres", "ALERT the database cannot be read, so the messages, the reports and the models are not checked"),
    ],
)
def test_check_that_is_impossible_is_an_alert(stand: Stand, service: str, alert: str) -> None:
    stand.containers[service] = "Exited (0) 1 minute ago"
    assert stand.check() == (1, [f"ALERT {service} does not run", alert])


def test_queue_without_a_consumer_is_an_alert(stand: Stand) -> None:
    stand.queues[0] = "send-email-requested 7 0"
    assert stand.check() == (1, ["ALERT queues without a consumer: send-email-requested"])


def test_outbox_that_does_not_send_is_an_alert(stand: Stand) -> None:
    stand.outbox[1] = "interview.outbox_messages 4 121"
    assert stand.check() == (1, ["ALERT interview.outbox_messages does not send"])


def test_late_reports_are_an_alert(stand: Stand) -> None:
    stand.late = 2
    assert stand.check() == (1, ["ALERT 2 reports are late"])


def test_smaller_stack_names_its_services(stand: Stand) -> None:
    del stand.containers["analyze-service"]
    assert stand.check(MONITOR_SERVICES="platform-core postgres rabbitmq") == (0, [])
