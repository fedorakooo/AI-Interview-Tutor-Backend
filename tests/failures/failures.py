"""One interview per stopped service. The phases are separate processes, so a stopped service cannot take them down."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from api_client import ApiClient, wait_until
from cv_pdf import build_cv_pdf
from interview_client import InterviewClient
from scenario import CV_DATA, TURNS

STATES = Path("/failures/results")
RECOVERY_SECONDS = 150
# Three questions, the answer and the skip.
MESSAGES = 5


def create_client() -> ApiClient:
    return ApiClient(httpx.Client(timeout=30, trust_env=False))


def state_file(service: str) -> Path:
    return STATES / f"{service}.json"


def get_connection_token(api: ApiClient, state: dict[str, Any]) -> str:
    return api.call("POST", f"{state['session']}/connection-token", token=state["token"])["token"]


def prepare(service: str) -> None:
    """Answer one question, skip another one, which gives the report a verdict, and leave the interview open."""
    api = create_client()
    user, token = api.sign_up_verified()
    workspaces = api.call("GET", "/api/v1/workspaces", token=token)
    workspace = f"/api/v1/workspaces/{next(item['id'] for item in workspaces if item['kind'] == 'personal')}"
    catalogue = api.call("GET", f"{workspace}/training-catalogue", token=token)
    version_id = next(item["version_id"] for item in catalogue if item["key"] == "python")
    session = api.call(
        "POST",
        f"{workspace}/interview-sessions",
        expect=201,
        token=token,
        headers={"Idempotency-Key": str(uuid4())},
        json={"template_version_id": version_id, "level": "junior", "language": "ru"},
    )
    state = {
        "email": user["email"],
        "token": token,
        "workspace": workspace,
        "session": f"{workspace}/interview-sessions/{session['id']}",
        "is_ended": False,
    }
    with InterviewClient(get_connection_token(api, state)) as client:
        client.read_messages(1)
        client.send_answer(TURNS[0].answer)
        client.read_messages(1)
        client.send_skip(str(uuid4()))
        client.read_messages(1)
    state["connection_token"] = get_connection_token(api, state)
    state_file(service).write_text(json.dumps(state))


def submit_cv(service: str) -> None:
    """Upload a CV and leave its analysis to the worker, which the script kills while it holds the task."""
    api, state = create_client(), json.loads(state_file(service).read_text())
    file = ("cv.pdf", build_cv_pdf(), "application/pdf")
    state["cv"] = api.submit_cv(state["token"], state["workspace"].rsplit("/", 1)[-1], file)
    state_file(service).write_text(json.dumps(state))


def check_cv(api: ApiClient, state: dict[str, Any]) -> None:
    found = api.wait_for_cv(state["token"], state["workspace"].rsplit("/", 1)[-1], state["cv"])
    assert found["status"] == "completed", f"the analysis of the CV is {found['status']}"
    assert found["data"]["specialization"] == CV_DATA["specialization"], "the analysis has other data"


def end_while_stopped(service: str) -> None:
    """End the interview without the service. Some services are needed for it, and then it is ended after the return."""
    state = json.loads(state_file(service).read_text())
    try:
        with InterviewClient(state["connection_token"]) as client:
            client.read_messages(MESSAGES)
            client.send_end()
            client.read_session_completed()
        state["is_ended"] = True
    except Exception as error:
        print(f"{service}: the interview cannot be ended now ({type(error).__name__})")
    state_file(service).write_text(json.dumps(state))


def check(service: str) -> str | None:
    """Return the reason of a failure."""
    api, state = create_client(), json.loads(state_file(service).read_text())
    token = state["token"]
    try:
        if not state["is_ended"]:
            # The conversation so far must have survived.
            with InterviewClient(get_connection_token(api, state)) as client:
                texts = [message.text for message in client.read_messages(MESSAGES)]
                assert TURNS[0].answer in texts, "the answer is lost"
                client.send_end()
                client.read_session_completed()

        def is_reported() -> bool:
            return bool(api.call("GET", state["session"], token=token)["status"] == "completed") and _has_report()

        def _has_report() -> bool:
            messages = api.call("GET", "http://fake-ses:8080/messages", params={"to": state["email"]})
            return any(item["subject"] == "Your interview report is ready" for item in messages)

        wait_until(is_reported, description="the report and its email", timeout=RECOVERY_SECONDS)
        api.wait_for_email(state["email"], "Your interview report is ready")
        report = api.call("GET", f"{state['session']}/report", token=token)
        assert report["status"] == "ready", f"the report is {report['status']}"
        usage = api.call("GET", f"{state['workspace']}/billing/entitlements", token=token)["usage"]
        assert usage == {"interviews_used": 1, "interviews_reserved": 0}, f"wrong usage {usage}"
        if "cv" in state:
            check_cv(api, state)
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return None


def main(phase: str, services: list[str]) -> int:
    if phase in ("cv", "end"):
        for service in services:
            (submit_cv if phase == "cv" else end_while_stopped)(service)
        return 0
    with ThreadPoolExecutor(len(services)) as pool:
        if phase == "prepare":
            list(pool.map(prepare, services))
            return 0
        failures = dict(zip(services, pool.map(check, services), strict=True))
    for service, reason in failures.items():
        print(f"{'FAILED' if reason else 'ok    '} {service}{f': {reason}' if reason else ''}")
    return int(any(failures.values()))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
