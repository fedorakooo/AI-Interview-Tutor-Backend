import re
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx

PLATFORM_CORE_URL = "http://platform-core:8000"
INTERVIEW_URL = "http://interview-service:8001"
INTERVIEW_WS_URL = "ws://interview-service:8001/api/v1/interview/ws"
FAKE_LLM_URL = "http://fake-llm:8080"
FAKE_SES_URL = "http://fake-ses:8080"

# The routes of the gateway in the Infra repository.
ROUTES = (
    "/api/v1/auth/",
    "/api/v1/user/",
    "/api/v1/users",
    "/api/v1/billing/",
    "/api/v1/workspaces",
    "/api/v1/workspace-invitations/",
)

PASSWORD = "E2e-Passw0rd"


def absolute_url(path: str) -> str:
    """Return the address behind the gateway, which sends only the known routes to Platform Core."""
    assert path.startswith(ROUTES), f"The gateway has no route for {path}"
    return PLATFORM_CORE_URL + path


class ApiClient:
    """HTTP client that fails the test on any status other than the expected one."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def call(
        self,
        method: str,
        url: str,
        *,
        expect: int = 200,
        token: str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        headers = {**(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})}
        url = absolute_url(url) if url.startswith("/") else url
        response = self._http.request(method, url, headers=headers, **kwargs)
        route = f"{method} {response.url.host}{response.url.path}"
        assert response.status_code == expect, f"{route}: {response.status_code}, expected {expect}: {response.text}"
        return response.json() if response.content else None

    def sign_up(self) -> dict[str, Any]:
        suffix = uuid4().hex[:12]
        return self.call(
            "POST",
            "/api/v1/auth/signup",
            expect=201,
            json={
                "first_name": "Robin",
                "second_name": "Sample",
                "username": f"e2e{suffix}",
                "phone_number": f"+1{uuid4().int % 10**10:010d}",
                "password": PASSWORD,
                "email": f"e2e-{suffix}@example.com",
            },
        )

    def log_in(self, username: str) -> dict[str, str]:
        return self.call("POST", "/api/v1/auth/token", data={"username": username, "password": PASSWORD})

    def wait_for_email(self, email: str, subject: str) -> str:
        """Return the text of the only email with this subject that notification-service sent to the test sink."""

        def find() -> list[str]:
            messages = self.call("GET", f"{FAKE_SES_URL}/messages", params={"to": email})
            return [item["text"] for item in messages if item["subject"] == subject]

        texts = wait_until(find, description=f"the email {subject!r}", timeout=60)
        assert len(texts) == 1, f"Expected one email {subject!r}, got {len(texts)}"
        return texts[0]

    def wait_for_email_token(self, email: str, subject: str = "Verify your email") -> str:
        match = re.search(r"[?&]token=(\S+)", self.wait_for_email(email, subject))
        assert match, f"The email {subject!r} has no token link"
        return match[1]

    def sign_up_verified(self) -> tuple[dict[str, Any], str]:
        """Create an account, open the link of its verification email and return the profile with an access token."""
        user = self.sign_up()
        self.call("POST", f"/api/v1/auth/verify-email/{self.wait_for_email_token(user['email'])}")
        return user, self.log_in(user["username"])["access_token"]

    def wait_for_catalogue(self, token: str, workspace_id: str) -> list[dict[str, Any]]:
        """Return the system templates, which Core loads after its start."""

        def read() -> list[dict[str, Any]]:
            return self.call("GET", f"/api/v1/workspaces/{workspace_id}/training-catalogue", token=token)

        return wait_until(read, description="the system templates", timeout=30)

    def submit_cv(self, token: str, workspace_id: str, file: tuple[str, bytes, str]) -> str:
        """Agree to the analysis, upload a CV and return its id without waiting."""
        [consent] = self.call("GET", "/api/v1/user/me/consents", token=token)
        accepted = {"kind": consent["kind"], "document_version": consent["document_version"]}
        self.call("POST", "/api/v1/user/me/consents", expect=201, token=token, json=accepted)
        path = f"/api/v1/workspaces/{workspace_id}/cvs"
        return str(self.call("POST", path, expect=202, token=token, files={"file": file})["id"])

    def wait_for_cv(self, token: str, workspace_id: str, cv_id: str) -> dict[str, Any]:
        """Return the CV when its analysis has ended."""

        def finished() -> dict[str, Any] | None:
            found = self.call("GET", f"/api/v1/workspaces/{workspace_id}/cvs/{cv_id}", token=token)
            return found if found["status"] != "pending" else None

        return wait_until(finished, description="the CV analysis", timeout=180)

    def upload_cv(self, token: str, workspace_id: str, file: tuple[str, bytes, str]) -> dict[str, Any]:
        """Agree to the analysis, upload a CV and return the finished analysis."""
        return self.wait_for_cv(token, workspace_id, self.submit_cv(token, workspace_id, file))

    def count_llm_tokens(self) -> tuple[int, int]:
        """Return the input and the output tokens of all the replies of the fake LLM server."""
        calls = self.call("GET", f"{FAKE_LLM_URL}/calls")
        return sum(call["input_tokens"] for call in calls), sum(call["output_tokens"] for call in calls)

    def assert_llm_requests_expected(self) -> None:
        assert self.call("GET", f"{FAKE_LLM_URL}/unexpected") == []


def has_file(prefix: str) -> bool:
    """Check the storage for a file whose key starts with the prefix."""
    listing = httpx.get("http://localstack:4566/cv-uploads", params={"prefix": prefix})
    assert listing.status_code == 200
    return "<Key>" in listing.text


def wait_until[T](check: Callable[[], T], *, description: str, timeout: float) -> T:
    """Poll until the check returns a truthy value and fail when the timeout expires."""
    deadline = time.monotonic() + timeout
    while not (result := check()):
        if time.monotonic() >= deadline:
            raise AssertionError(f"Timed out after {timeout:.0f} s waiting for {description}")
        time.sleep(0.5)
    return result
