from uuid import uuid4

import httpx
import pytest
from shared_models.cv import CvAnalysisView, CVData, ExperienceItem, SkillItem
from shared_models.messaging import AnalysisStatus
from src.domain.exceptions.assessment_context_errors import AssessmentContextUnavailableError
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.cv_experience import CvExperience
from src.infrastructure.platform_core.candidate_cv_client import CandidateCvClient

SERVICE_TOKEN = "internal-secret"


def build_client(handler: httpx.MockTransport) -> CandidateCvClient:
    return CandidateCvClient(
        client=httpx.AsyncClient(transport=handler), base_url="http://platform-core:8000/", service_token=SERVICE_TOKEN
    )


async def test_returns_the_cv_and_sends_the_internal_token() -> None:
    cv = CVData(
        specialization="Backend",
        skills=[SkillItem(name="Python")],
        experience=[ExperienceItem(company="Northwind", role="Developer", technologies=["FastAPI"])],
    )
    view = CvAnalysisView(correlation_id=uuid4(), status=AnalysisStatus.COMPLETED, cv=cv)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=view.model_dump_json())

    result = await build_client(httpx.MockTransport(handler)).get(view.correlation_id)

    assert result == CandidateCv(
        specialization="Backend",
        skills=("Python",),
        experience=(CvExperience(role="Developer", company="Northwind", technologies=("FastAPI",)),),
    )
    assert str(seen[0].url) == f"http://platform-core:8000/api/internal/cv-analyses/{view.correlation_id}"
    assert seen[0].headers["X-Internal-Service-Token"] == SERVICE_TOKEN


@pytest.mark.parametrize("status", [AnalysisStatus.PENDING, AnalysisStatus.FAILED])
async def test_a_cv_without_a_result_is_not_available(status: AnalysisStatus) -> None:
    view = CvAnalysisView(correlation_id=uuid4(), status=status)
    client = build_client(httpx.MockTransport(lambda request: httpx.Response(200, content=view.model_dump_json())))

    assert await client.get(view.correlation_id) is None


async def test_an_unknown_cv_is_not_available() -> None:
    client = build_client(httpx.MockTransport(lambda request: httpx.Response(404)))

    assert await client.get(uuid4()) is None


@pytest.mark.parametrize(
    "response", [httpx.Response(401), httpx.Response(500), httpx.Response(200, json={"status": "completed"})]
)
async def test_a_wrong_answer_is_a_temporary_failure(response: httpx.Response) -> None:
    with pytest.raises(AssessmentContextUnavailableError):
        await build_client(httpx.MockTransport(lambda request: response)).get(uuid4())


async def test_a_network_failure_is_temporary() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(AssessmentContextUnavailableError):
        await build_client(httpx.MockTransport(handler)).get(uuid4())
