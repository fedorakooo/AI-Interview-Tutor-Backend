import asyncio

import pytest
from src.application.services.connection_watch_service import ConnectionWatchService
from src.domain.exceptions.session_errors import SessionErasedError, SessionReplacedError

from tests.fakes.harness import Harness

INTERVAL_SECONDS = 0.01


def watch(harness: Harness) -> asyncio.Task:
    service = ConnectionWatchService(harness.journal, INTERVAL_SECONDS)
    return asyncio.create_task(service.wait_until_refused(harness.connection))


async def test_watch_ends_when_a_newer_connection_takes_over() -> None:
    harness = Harness()
    watching = watch(harness)
    await asyncio.sleep(INTERVAL_SECONDS * 5)
    assert not watching.done()

    await harness.reconnect()

    with pytest.raises(SessionReplacedError):
        await asyncio.wait_for(watching, timeout=5)


async def test_watch_ends_when_the_session_is_erased() -> None:
    harness = Harness()
    watching = watch(harness)

    await harness.container.data_erasure_service.erase(harness.session_id)

    with pytest.raises(SessionErasedError):
        await asyncio.wait_for(watching, timeout=5)


async def test_watch_survives_an_outage_of_the_database() -> None:
    harness = Harness()
    harness.journal.unavailable = True
    watching = watch(harness)
    await asyncio.sleep(INTERVAL_SECONDS * 5)
    assert not watching.done()

    harness.journal.unavailable = False
    await harness.reconnect()

    with pytest.raises(SessionReplacedError):
        await asyncio.wait_for(watching, timeout=5)
