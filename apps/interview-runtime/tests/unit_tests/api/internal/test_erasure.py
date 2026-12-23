import asyncio
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.api.exception_handler import exception_container
from src.api.internal.router import router as internal_router
from src.config import settings
from src.domain.entities.feedback_entry import FeedbackEntry
from src.domain.entities.review_entry import ReviewEntry
from src.domain.events.session_started import SessionStarted
from src.domain.value_objects.candidate_cv import CandidateCv

from tests.fakes.builders import build_assessment, build_context, build_events
from tests.fakes.stack import FIXED_NOW, FakeStack

TOKEN = "internal-secret"


def api(stack: FakeStack) -> TestClient:
    app = FastAPI()
    app.include_router(internal_router)
    exception_container(app)
    app.state.container = stack.container
    return TestClient(app, headers={"X-Internal-Service-Token": TOKEN})


@pytest.fixture(autouse=True)
def internal_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "internal_service_token", TOKEN)


def stack_with_data(*attempt_ids: UUID) -> FakeStack:
    """Store two events, a report with one review and two versions of the feedback for every attempt."""
    stack = FakeStack()

    async def store() -> None:
        for attempt_id in attempt_ids:
            stack.event_repository.events[attempt_id] = [
                replace(event, session_id=attempt_id) for event in build_events()[:2]
            ]
            await stack.assessment_repository.save(replace(build_assessment(), session_id=attempt_id))
            review = ReviewEntry(review_id=uuid4(), author_id=uuid4(), created_at=FIXED_NOW, comment="Checked")
            await stack.assessment_repository.add_review(attempt_id, "databases", review)
            for version in (1, 2):
                await stack.feedback_repository.append(
                    FeedbackEntry(
                        session_id=attempt_id, version=version, text="Text", source="generated", created_at=FIXED_NOW
                    )
                )

    asyncio.run(store())
    return stack


def test_internal_api_erases_under_the_session_lock_and_requires_the_token() -> None:
    attempt_id, other_id = uuid4(), uuid4()
    stack = stack_with_data(attempt_id, other_id)
    client = api(stack)

    response = client.post(f"/api/internal/erasure/{attempt_id}")

    assert response.status_code == 200
    assert response.json() == {
        "attempt_id": str(attempt_id),
        "deleted": {"events": 2, "assessments": 1, "reviews": 1, "feedback": 2},
    }
    assert set(stack.event_repository.events) == {other_id}
    assert stack.lock.held == set()
    client.headers.pop("X-Internal-Service-Token")
    assert client.post(f"/api/internal/erasure/{attempt_id}").status_code == 401


def test_internal_api_erases_only_the_cv_and_keeps_the_interview() -> None:
    attempt_id, stack = uuid4(), FakeStack()
    context = build_context(kind="personal", cv=CandidateCv(specialization="Backend", skills=("Python",)))
    started, question = build_events()[:2]
    assert isinstance(started, SessionStarted)
    stack.event_repository.events[attempt_id] = [replace(started, context=context), question]
    client = api(stack)

    responses = [client.post(f"/api/internal/erasure/{attempt_id}/cv") for _ in range(2)]

    assert [response.status_code for response in responses] == [200, 200]
    assert responses[0].json() == {"attempt_id": str(attempt_id), "deleted": {"cvs": 1}}
    stored = stack.event_repository.events[attempt_id]
    assert stored == [replace(started, context=replace(context, cv=CandidateCv())), question]
    stack.lock.held.add(attempt_id)
    assert client.post(f"/api/internal/erasure/{attempt_id}/cv").status_code == 409
    client.headers.pop("X-Internal-Service-Token")
    assert client.post(f"/api/internal/erasure/{attempt_id}/cv").status_code == 401


def test_a_running_interview_is_not_erased() -> None:
    attempt_id = uuid4()
    stack = stack_with_data(attempt_id)
    stack.lock.held.add(attempt_id)
    client = api(stack)

    assert client.post(f"/api/internal/erasure/{attempt_id}").status_code == 409
    assert attempt_id in stack.event_repository.events
