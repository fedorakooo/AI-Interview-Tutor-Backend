import asyncio
from collections.abc import Callable

import httpx
import pytest

from platform_core.learning.entities import LinkResult
from platform_core.learning.links import MAX_REDIRECTS, USER_AGENT, HttpLinkProbe

URL = "https://docs.example.org/page"
HOSTS = {"docs.example.org", "www.example.org"}


class Site:
    def __init__(self, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    async def check(self, addresses: tuple[str, ...] = ("93.184.216.34",)) -> LinkResult:
        async def resolve(_: str) -> list[str]:
            return list(addresses)

        return await HttpLinkProbe(resolve, httpx.MockTransport(self.handle)).check(URL, HOSTS)


def redirect_to(location: str) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        if str(request.url) == URL:
            return httpx.Response(302, headers={"Location": location})
        return httpx.Response(200)

    return answer


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (200, LinkResult.AVAILABLE),
        (404, LinkResult.UNAVAILABLE),
        (410, LinkResult.UNAVAILABLE),
        (503, LinkResult.UNAVAILABLE),
        (302, LinkResult.UNAVAILABLE),
        (403, LinkResult.UNKNOWN),
        (429, LinkResult.UNKNOWN),
    ],
)
async def test_status_of_the_page(status: int, expected: LinkResult) -> None:
    site = Site(lambda _: httpx.Response(status))
    assert await site.check() == expected
    [request] = site.requests
    assert (request.method, request.headers["user-agent"]) == ("GET", USER_AGENT)
    assert "authorization" not in request.headers


@pytest.mark.parametrize("location", ["/moved", "https://www.example.org/moved"])
async def test_redirect_inside_the_catalogue_is_followed(location: str) -> None:
    site = Site(redirect_to(location))
    assert await site.check() == LinkResult.AVAILABLE
    assert len(site.requests) == 2


@pytest.mark.parametrize(
    "location",
    [
        "http://docs.example.org/page",
        "https://evil.example/page",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/admin",
        "https://docs.example.org:8443/page",
        "https://docs.example.org@evil.example/page",
        "file:///etc/passwd",
    ],
)
async def test_redirect_to_another_address_is_not_opened(location: str) -> None:
    site = Site(redirect_to(location))
    assert await site.check() == LinkResult.UNAVAILABLE
    assert len(site.requests) == 1


async def test_endless_redirect_is_stopped() -> None:
    site = Site(lambda _: httpx.Response(302, headers={"Location": URL}))
    assert await site.check() == LinkResult.UNAVAILABLE
    assert len(site.requests) == MAX_REDIRECTS + 1


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fd00::1"])
async def test_name_with_a_private_address_is_not_opened(address: str) -> None:
    site = Site(lambda _: httpx.Response(200))
    assert await site.check(("93.184.216.34", address)) == LinkResult.NO_ANSWER
    assert site.requests == []


async def test_broken_connection_gives_no_answer() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert await Site(refuse).check() == LinkResult.NO_ANSWER


async def test_slow_site_is_stopped() -> None:
    async def resolve(_: str) -> list[str]:
        await asyncio.sleep(60)
        return []

    assert await HttpLinkProbe(resolve, timeout_seconds=0.01).check(URL, HOSTS) == LinkResult.NO_ANSWER
