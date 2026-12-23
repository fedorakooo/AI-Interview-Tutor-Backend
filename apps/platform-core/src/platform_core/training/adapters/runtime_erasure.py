from collections.abc import Collection
from datetime import datetime, timedelta
from itertools import batched
from typing import Final
from uuid import UUID

import httpx
from sqlalchemy import and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.training.adapters.models import RuntimeErasureORM
from platform_core.training.application.interfaces import (
    IRuntimeData,
    IRuntimeErasureRepository,
    RuntimeErasure,
    RuntimeErasureError,
)

BATCH_SIZE: Final = 1000
FIRST_RETRY: Final = timedelta(seconds=10)
LONGEST_RETRY: Final = timedelta(minutes=15)


class RuntimeErasureRepository(IRuntimeErasureRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self, session_ids: Collection[UUID], now: datetime, *, user_id: UUID | None = None, only_cv: bool = False
    ) -> None:
        for ids in batched(session_ids, BATCH_SIZE):
            statement = insert(RuntimeErasureORM).values(
                [{"session_id": item, "user_id": user_id, "only_cv": only_cv, "next_attempt_at": now} for item in ids]
            )
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=[RuntimeErasureORM.session_id],
                    set_={
                        "user_id": func.coalesce(statement.excluded.user_id, RuntimeErasureORM.user_id),
                        "only_cv": and_(RuntimeErasureORM.only_cv, statement.excluded.only_cv),
                        "attempts": 0,
                        "next_attempt_at": statement.excluded.next_attempt_at,
                    },
                )
            )

    async def take(self, now: datetime) -> RuntimeErasure | None:
        row = await self._session.scalar(
            select(RuntimeErasureORM)
            .where(RuntimeErasureORM.next_attempt_at <= now)
            .order_by(RuntimeErasureORM.next_attempt_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        row.next_attempt_at = now + min(FIRST_RETRY * 2 ** min(row.attempts, 10), LONGEST_RETRY)
        row.attempts += 1
        await self._session.flush()
        return RuntimeErasure(row.session_id, row.only_cv, row.attempts)

    async def finish(self, erasure: RuntimeErasure) -> None:
        await self._session.execute(
            delete(RuntimeErasureORM).where(
                RuntimeErasureORM.session_id == erasure.session_id, RuntimeErasureORM.only_cv == erasure.only_cv
            )
        )

    async def has_any(self, user_id: UUID) -> bool:
        found = await self._session.scalar(
            select(RuntimeErasureORM.session_id).where(RuntimeErasureORM.user_id == user_id).limit(1)
        )
        return found is not None


class RuntimeData(IRuntimeData):
    """The internal API of Interview Runtime."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        """``client`` has the address, the token and the timeout."""
        self._client = client

    async def erase(self, session_id: UUID, *, only_cv: bool) -> None:
        path = f"/api/internal/erasure/{session_id}"
        try:
            response = await self._client.post(f"{path}/cv" if only_cv else path)
        except httpx.HTTPError as error:
            raise RuntimeErasureError(type(error).__name__) from None
        # A running interview answers 409 and is erased after its end.
        if response.status_code != httpx.codes.OK:
            raise RuntimeErasureError(f"HTTP {response.status_code}")
