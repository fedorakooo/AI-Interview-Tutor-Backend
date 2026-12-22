"""The regular check of the links. It opens only addresses of the catalogue, one at a time."""

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable, Collection
from typing import Final

import httpx

from platform_core.learning.addresses import get_public_host
from platform_core.learning.entities import CHECK_RETRY, LinkResult
from platform_core.learning.interfaces import ILearningUnitOfWork, ILinkProbe
from platform_core.platform.clock import Clock

logger = logging.getLogger(__name__)

USER_AGENT: Final = "Mozilla/5.0 (compatible; LinkCheck/1.0)"
MAX_REDIRECTS: Final = 3
STEP_TIMEOUT_SECONDS: Final = 10
TOTAL_TIMEOUT_SECONDS: Final = 30


async def resolve_host(host: str) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [str(item[4][0]) for item in found]


class HttpLinkProbe(ILinkProbe):
    """Reads only the status and never the page.

    A redirect can lead only to a host of the catalogue. The address of a host is checked before the request, and the
    certificate then proves that the answer comes from this host and not from a service of our network.
    """

    def __init__(
        self,
        resolve: Callable[[str], Awaitable[list[str]]] = resolve_host,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = TOTAL_TIMEOUT_SECONDS,
    ) -> None:
        self._resolve = resolve
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    async def check(self, url: str, allowed_hosts: Collection[str]) -> LinkResult:
        try:
            async with (
                asyncio.timeout(self._timeout_seconds),
                # The environment can hold credentials and a proxy, which no foreign site may get.
                httpx.AsyncClient(
                    transport=self._transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=STEP_TIMEOUT_SECONDS,
                    headers={"User-Agent": USER_AGENT},
                ) as client,
            ):
                return await self._open(client, url, allowed_hosts)
        except (httpx.HTTPError, OSError, TimeoutError):
            return LinkResult.NO_ANSWER

    async def _open(self, client: httpx.AsyncClient, url: str, allowed_hosts: Collection[str]) -> LinkResult:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                host = get_public_host(url)
            except ValueError:
                return LinkResult.UNAVAILABLE
            if host not in allowed_hosts:
                return LinkResult.UNAVAILABLE
            if not await self._is_public(host):
                return LinkResult.NO_ANSWER
            async with client.stream("GET", url) as response:
                status, location = response.status_code, response.headers.get("location")
            if response.is_redirect and location:
                try:
                    url = str(httpx.URL(url).join(location))
                except httpx.InvalidURL:
                    return LinkResult.UNAVAILABLE
                continue
            if status == httpx.codes.OK:
                return LinkResult.AVAILABLE
            if status in (httpx.codes.FORBIDDEN, httpx.codes.TOO_MANY_REQUESTS):
                return LinkResult.UNKNOWN
            return LinkResult.UNAVAILABLE
        return LinkResult.UNAVAILABLE

    async def _is_public(self, host: str) -> bool:
        addresses = await self._resolve(host)
        return bool(addresses) and all(ipaddress.ip_address(item).is_global for item in addresses)


class CheckLinks:
    """A step of a background task. Every step opens at most one link, so the interval of the task limits the rate."""

    def __init__(self, unit_of_work: Callable[[], ILearningUnitOfWork], probe: ILinkProbe, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._probe = probe
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            link = await uow.links.take_due(now)
            if link is None:
                return False
            # Another instance must not take the same link, and a crash must not repeat the request at once.
            link.next_check_at = now + CHECK_RETRY
            await uow.links.save(link)
            hosts = await uow.links.get_hosts()

        result = await self._probe.check(link.url, hosts)

        async with self._unit_of_work() as uow:
            current = await uow.links.get(link.source_id)
            if current is None or current.hidden_at is not None:
                return False
            others_work = current.failing_since is not None and await uow.links.is_another_available_since(
                current.source_id, current.failing_since
            )
            current.record(result, self._clock(), others_work=others_work)
            await uow.links.save(current)
        if result != LinkResult.AVAILABLE:
            logger.warning(
                "Source link did not open source_id=%s result=%s failures=%s is_hidden=%s",
                current.source_id,
                result,
                current.failures,
                current.hidden_at is not None,
            )
        return False
