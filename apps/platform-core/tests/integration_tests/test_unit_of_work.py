import asyncio
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@pytest_asyncio.fixture
async def uow(
    engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[SqlAlchemyUnitOfWork]:
    async with engine.begin() as connection:
        await connection.execute(text("DROP TABLE IF EXISTS uow_first, uow_second"))
        await connection.execute(text("CREATE TABLE uow_first (id int PRIMARY KEY)"))
        await connection.execute(
            text("CREATE TABLE uow_second (id int REFERENCES uow_first (id) DEFERRABLE INITIALLY DEFERRED)")
        )
    yield SqlAlchemyUnitOfWork(session_factory)
    async with engine.begin() as connection:
        await connection.execute(text("DROP TABLE uow_first, uow_second"))


async def count_rows(engine: AsyncEngine) -> tuple[int, int]:
    async with engine.connect() as connection:
        row = (
            await connection.execute(text("SELECT (SELECT count(*) FROM uow_first), (SELECT count(*) FROM uow_second)"))
        ).one()
    return row[0], row[1]


async def write_both(uow: SqlAlchemyUnitOfWork) -> None:
    await uow.session.execute(text("INSERT INTO uow_first VALUES (1)"))
    await uow.session.execute(text("INSERT INTO uow_second VALUES (1)"))


async def test_success_commits_every_change(uow: SqlAlchemyUnitOfWork, engine: AsyncEngine) -> None:
    async with uow:
        await write_both(uow)
    assert await count_rows(engine) == (1, 1)


async def test_exception_rolls_back_every_change(uow: SqlAlchemyUnitOfWork, engine: AsyncEngine) -> None:
    with pytest.raises(ValueError, match="business rule"):
        async with uow:
            await write_both(uow)
            raise ValueError("business rule")
    assert await count_rows(engine) == (0, 0)
    assert engine.pool.checkedout() == 0  # type: ignore[attr-defined]


async def test_failed_commit_rolls_back_every_change(uow: SqlAlchemyUnitOfWork, engine: AsyncEngine) -> None:
    with pytest.raises(IntegrityError):
        async with uow:
            await write_both(uow)
            await uow.session.execute(text("INSERT INTO uow_second VALUES (2)"))
    assert await count_rows(engine) == (0, 0)


async def test_cancellation_rolls_back_every_change(uow: SqlAlchemyUnitOfWork, engine: AsyncEngine) -> None:
    written = asyncio.Event()

    async def work() -> None:
        async with uow:
            await write_both(uow)
            written.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await written.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await count_rows(engine) == (0, 0)


async def test_session_is_available_only_inside_the_block(uow: SqlAlchemyUnitOfWork) -> None:
    with pytest.raises(RuntimeError):
        _ = uow.session
    async with uow:
        with pytest.raises(RuntimeError):
            await uow.__aenter__()
    with pytest.raises(RuntimeError):
        _ = uow.session
