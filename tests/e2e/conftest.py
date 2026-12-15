from collections.abc import Iterator

import httpx
import pytest
from api_client import USER_MANAGEMENT_URL, ApiClient


@pytest.fixture
def api() -> Iterator[ApiClient]:
    with httpx.Client(base_url=USER_MANAGEMENT_URL, timeout=60, trust_env=False) as http:
        yield ApiClient(http)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """Fail the run when a test was skipped, so that a missing service can never look like a success."""
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter.stats.get("skipped") and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
