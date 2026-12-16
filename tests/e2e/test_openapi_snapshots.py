import difflib
import json
import os
from pathlib import Path

import pytest
from api_client import INTERVIEW_URL, PLATFORM_CORE_URL, USER_MANAGEMENT_URL, ApiClient

SNAPSHOTS = Path(__file__).parent / "snapshots"


@pytest.mark.parametrize(
    ("name", "url"),
    [
        ("platform-core", PLATFORM_CORE_URL),
        ("user-management", USER_MANAGEMENT_URL),
        ("interview-service", INTERVIEW_URL),
    ],
)
def test_openapi_matches_snapshot(api: ApiClient, name: str, url: str) -> None:
    path = SNAPSHOTS / f"{name}.openapi.json"
    current = json.dumps(api.call("GET", f"{url}/openapi.json"), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("E2E_UPDATE_SNAPSHOTS"):
        path.write_text(current, encoding="utf-8", newline="\n")
        return

    saved = path.read_text(encoding="utf-8")
    diff = "\n".join(
        difflib.unified_diff(saved.splitlines(), current.splitlines(), "snapshot", "running service", lineterm="")
    )
    assert not diff, f"The public contract of {name} changed, see tests/e2e/README.md to accept it:\n{diff}"
