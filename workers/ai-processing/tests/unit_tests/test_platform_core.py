from collections.abc import Callable
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from src.adapters.platform_core import PlatformCoreReports, create_client
from src.application.errors import ReportGoneError, ReportTextsError
from src.config import PlatformCoreSettings

from tests.fakes import QUOTE, make_report


def source(handler: Callable[[httpx.Request], httpx.Response]) -> PlatformCoreReports:
    return PlatformCoreReports(httpx.AsyncClient(base_url="http://core", transport=httpx.MockTransport(handler)))


async def test_input_is_read_from_the_internal_api() -> None:
    report = make_report()
    paths = []

    def answer(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, text=report.model_dump_json())

    assert await source(answer).get_input(report.assessment_id) == report
    assert paths == [f"/api/internal/assessments/{report.assessment_id}/report-texts-input"]


async def test_client_sends_the_token_of_the_service() -> None:
    async with create_client(
        PlatformCoreSettings(url="http://core", internal_service_token=SecretStr("secret"))
    ) as client:
        assert client.headers["X-Internal-Service-Token"] == "secret"


async def test_missing_report_is_gone() -> None:
    with pytest.raises(ReportGoneError):
        await source(lambda request: httpx.Response(404)).get_input(uuid4())


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize(
    ("handler", "code"),
    [
        (refuse, "PLATFORM_CORE_UNAVAILABLE"),
        (lambda request: httpx.Response(503), "PLATFORM_CORE_HTTP_503"),
        (lambda request: httpx.Response(401), "PLATFORM_CORE_HTTP_401"),
        (lambda request: httpx.Response(200, json={"quotes": QUOTE}), "INVALID_INPUT"),
    ],
)
async def test_other_failures_are_repeated_and_quote_nobody(
    handler: Callable[[httpx.Request], httpx.Response], code: str
) -> None:
    with pytest.raises(ReportTextsError) as caught:
        await source(handler).get_input(uuid4())

    assert (caught.value.code, caught.value.retryable, str(caught.value)) == (code, True, code)
    assert caught.value.__suppress_context__
