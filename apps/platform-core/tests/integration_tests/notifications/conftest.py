from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from tests.integration_tests.identity.conftest import Identity, running_identity
from tests.integration_tests.workspaces.conftest import Workspaces


@pytest_asyncio.fixture
async def identity(settings: Settings, engine: AsyncEngine) -> AsyncIterator[Identity]:
    async with running_identity(settings, engine) as identity:
        yield identity


@pytest.fixture
def workspaces(identity: Identity) -> Workspaces:
    return Workspaces(identity)
