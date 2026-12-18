from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from shared_models.assessment import AssessmentMode, CvPolicy
from shared_models.assessment.mocks import mock_template
from shared_models.interview import (
    CvSnapshot,
    CvSnapshotExperience,
    InterviewLanguage,
    TrainingTemplateSnapshot,
    TrainingTopic,
)
from shared_models.interview import InterviewContext as ContractInterviewContext
from shared_models.interview import InterviewLevel as ContractInterviewLevel
from src.domain.enums.interview_level import InterviewLevel
from src.domain.exceptions.interview_context_errors import (
    InterviewContextNotFoundError,
    InterviewContextUnavailableError,
    InterviewNotReadyError,
)
from src.domain.value_objects.candidate_cv import CandidateCv
from src.infrastructure.mappers.interview_context_mapper import InterviewContextMapper
from src.infrastructure.platform_core.interview_context_client import CoreInterviewContextClient

SERVICE_TOKEN = "internal-secret"
SESSION_ID = uuid4()


def build_client(handler: httpx.MockTransport) -> CoreInterviewContextClient:
    return CoreInterviewContextClient(
        client=httpx.AsyncClient(transport=handler), base_url="http://platform-core:8000/", service_token=SERVICE_TOKEN
    )


def payload(**changes: Any) -> dict[str, Any]:
    return {
        "schema_version": 3,
        "session_id": str(SESSION_ID),
        "workspace_id": str(UUID(int=2)),
        "template": mock_template(CvPolicy.REQUIRED).model_dump(mode="json"),
        "template_version": 4,
        "level": "senior",
        "cv_policy": "required",
        "cv": {"specialization": "Backend", "skills": ["Python"]},
        "language": "ru",
        "start_deadline": "2026-12-16T10:30:00Z",
        "locale": "ru-BY",
    } | changes


async def test_returns_the_neutral_context_and_sends_the_internal_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=payload())

    context = await build_client(httpx.MockTransport(handler)).get_context(SESSION_ID)

    assert str(seen[0].url) == f"http://platform-core:8000/api/internal/interview-sessions/{SESSION_ID}/context"
    assert seen[0].headers["X-Internal-Service-Token"] == SERVICE_TOKEN
    assert (context.session_id, context.workspace_id) == (SESSION_ID, UUID(int=2))
    assert (context.level, context.locale) == (InterviewLevel.SENIOR, "ru-BY")
    assert context.cv == CandidateCv(specialization="Backend", skills=("Python",))
    assert context.language == context.template.language == "ru"
    assert (context.cv_reference, context.source_reference) == (None, None)


async def test_training_template_becomes_the_template_of_the_interview_and_survives_the_journal() -> None:
    template = {
        "level": "senior",
        "language": "ru",
        "duration_minutes": 45,
        "mode": "technical",
        "question_count": 9,
        "topics": [{"id": "sql", "skill": "SQL", "required": True, "weight": 100, "must_cover": ["Индексы"]}],
        "cv_policy": "required",
    }
    body = payload(template=template)

    context = await build_client(httpx.MockTransport(lambda request: httpx.Response(200, json=body))).get_context(
        SESSION_ID
    )

    [topic] = context.template.criteria
    assert (topic.id, topic.expected_level, topic.must_cover) == ("sql", "senior", ("Индексы",))
    assert (context.template.duration_minutes, context.template.red_flags) == (45, ())
    document = InterviewContextMapper.to_model(context)
    assert InterviewContextMapper.model_to_domain(SESSION_ID, document) == context


async def test_reads_the_context_that_core_builds_from_the_contract_models() -> None:
    """Core answers with exactly this model, and tests/unit_tests/training/test_session_context.py there checks it."""
    template = TrainingTemplateSnapshot(
        level=ContractInterviewLevel.JUNIOR,
        language=InterviewLanguage.RU,
        duration_minutes=30,
        mode=AssessmentMode.TECHNICAL,
        question_count=6,
        topics=[TrainingTopic(id="sql", skill="SQL", required=True, weight=100)],
    )
    cv = CvSnapshot(
        specialization="Backend",
        skills=["Python"],
        experience=[CvSnapshotExperience(role="Developer", company="Northwind", technologies=["SQL"])],
    )
    sent = ContractInterviewContext(
        session_id=SESSION_ID,
        workspace_id=UUID(int=2),
        template=template,
        template_version=3,
        level=template.level,
        cv_policy=template.cv_policy,
        cv=cv,
        language=template.language.value,
        start_deadline=datetime(2026, 12, 17, 10, 30, tzinfo=UTC),
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=sent.model_dump_json()))

    context = await build_client(transport).get_context(SESSION_ID)

    assert (context.level, context.language, context.template.language) == (InterviewLevel.JUNIOR, "ru", "ru")
    assert context.cv is not None and context.cv.experience[0].company == "Northwind"
    assert context.start_deadline == sent.start_deadline
    assert [topic.expected_level for topic in context.template.criteria] == ["junior"]


@pytest.mark.parametrize(
    ("status_code", "error"),
    [
        (404, InterviewContextNotFoundError),
        (409, InterviewNotReadyError),
        (401, InterviewContextUnavailableError),
        (500, InterviewContextUnavailableError),
    ],
)
async def test_maps_error_statuses(status_code: int, error: type[Exception]) -> None:
    client = build_client(httpx.MockTransport(lambda request: httpx.Response(status_code)))

    with pytest.raises(error):
        await client.get_context(SESSION_ID)


async def test_network_failure_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(InterviewContextUnavailableError):
        await build_client(httpx.MockTransport(handler)).get_context(SESSION_ID)


@pytest.mark.parametrize("changes", [{"schema_version": 2}, {"cv": {"user_name": "Alex Candidate"}}, {"cv": None}])
async def test_unexpected_body_is_unavailable(changes: dict[str, Any]) -> None:
    client = build_client(httpx.MockTransport(lambda request: httpx.Response(200, json=payload(**changes))))

    with pytest.raises(InterviewContextUnavailableError):
        await client.get_context(SESSION_ID)
