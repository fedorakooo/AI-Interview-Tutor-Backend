"""The order in which the Compose file runs the migrations."""

import re
from pathlib import Path

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yaml"


def test_runtime_migrates_only_after_platform_core_agreed() -> None:
    """Platform Core can refuse an update. The Runtime must not have deleted the data of the hiring flow by then."""
    text = COMPOSE.read_text(encoding="utf-8")
    [service] = re.findall(r"^  interview-migrations:\n(?:(?: {4}.*)?\n)+", text, re.MULTILINE)
    assert re.search(r"^ {6}platform-core-migrations:\n {8}condition: service_completed_successfully$", service, re.M)
