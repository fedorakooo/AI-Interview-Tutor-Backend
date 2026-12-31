from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.api.exception_handler import register_exception_handlers
from src.api.internal.router import router as internal_router
from src.config import settings
from src.domain.events.session_started import SessionStarted
from src.domain.value_objects.candidate_cv import CandidateCv

from tests.fakes.builders import build_context, build_events
from tests.fakes.stack import FakeStack

TOKEN = "internal-secret"


def api(stack: FakeStack) -> TestClient:
    app = FastAPI()
    app.include_router(internal_router)
    register_exception_handlers(app)
    app.state.container = stack.container
    return TestClient(app, headers={"X-Internal-Service-Token": TOKEN})


@pytest.fixture(autouse=True)
def internal_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "internal_service_token", TOKEN)


def stack_with_data(*session_ids: UUID) -> FakeStack:
    stack = FakeStack()
    for session_id in session_ids:
        stack.event_repository.events[session_id] = [
            replace(event, session_id=session_id) for event in build_events()[:2]
        ]
    return stack


def test_internal_api_erases_under_the_session_lock_and_requires_the_token() -> None:
    session_id, other_id = uuid4(), uuid4()
    stack = stack_with_data(session_id, other_id)
    client = api(stack)

    response = client.post(f"/api/internal/erasure/{session_id}")

    assert response.status_code == 200
    assert response.json() == {"session_id": str(session_id), "deleted": {"events": 2}}
    assert set(stack.event_repository.events) == {other_id}
    assert stack.lock.held == set()
    client.headers.pop("X-Internal-Service-Token")
    assert client.post(f"/api/internal/erasure/{session_id}").status_code == 401


def test_internal_api_erases_only_the_cv_and_keeps_the_interview() -> None:
    session_id, stack = uuid4(), FakeStack()
    context = build_context(kind="personal", cv=CandidateCv(specialization="Backend", skills=("Python",)))
    started, question = build_events()[:2]
    assert isinstance(started, SessionStarted)
    stack.event_repository.events[session_id] = [replace(started, context=context), question]
    client = api(stack)

    responses = [client.post(f"/api/internal/erasure/{session_id}/cv") for _ in range(2)]

    assert [response.status_code for response in responses] == [200, 200]
    assert responses[0].json() == {"session_id": str(session_id), "deleted": {"cvs": 1}}
    stored = stack.event_repository.events[session_id]
    assert stored == [replace(started, context=replace(context, cv=CandidateCv())), question]
    stack.lock.held.add(session_id)
    assert client.post(f"/api/internal/erasure/{session_id}/cv").status_code == 409
    client.headers.pop("X-Internal-Service-Token")
    assert client.post(f"/api/internal/erasure/{session_id}/cv").status_code == 401


def test_a_running_interview_is_not_erased() -> None:
    session_id = uuid4()
    stack = stack_with_data(session_id)
    stack.lock.held.add(session_id)
    client = api(stack)

    assert client.post(f"/api/internal/erasure/{session_id}").status_code == 409
    assert session_id in stack.event_repository.events
