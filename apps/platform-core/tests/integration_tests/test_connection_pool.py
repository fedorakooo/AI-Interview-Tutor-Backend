import asyncio

import pytest
from sqlalchemy import event, text

from platform_core.config import Settings
from platform_core.platform.db.engine import create_engine, create_service_engine


@pytest.mark.parametrize("role", ["requests", "background"])
async def test_a_repeated_burst_opens_no_new_connections(
    settings: Settings, migrated_database: None, role: str
) -> None:
    if role == "requests":
        engine = create_engine(settings.postgres)
    else:
        engine = create_service_engine(settings.postgres, settings.postgres_service)
    opened: list[object] = []
    event.listen(engine.sync_engine, "connect", lambda connection, _: opened.append(connection))

    async def query() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT pg_sleep(0.05)"))

    try:
        await asyncio.gather(*(query() for _ in range(30)))
        after_first_burst = len(opened)
        await asyncio.gather(*(query() for _ in range(30)))
    finally:
        await engine.dispose()

    assert after_first_burst > 1
    assert len(opened) == after_first_burst
