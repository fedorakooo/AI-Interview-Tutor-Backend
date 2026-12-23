from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.billing.adapters.models import QuizUseORM
from platform_core.billing.application.interfaces import IQuizUseRepository


class QuizUseRepository(IQuizUseRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def count(self, period_id: UUID) -> int:
        query = select(func.count()).where(QuizUseORM.period_id == period_id, QuizUseORM.is_returned.is_(False))
        return await self._session.scalar(query) or 0

    async def add(self, quiz_id: UUID, period_id: UUID) -> None:
        self._session.add(QuizUseORM(quiz_id=quiz_id, period_id=period_id))
        await self._session.flush()

    async def give_back(self, quiz_id: UUID) -> None:
        await self._session.execute(
            update(QuizUseORM).where(QuizUseORM.quiz_id == quiz_id).values(is_returned=True),
            execution_options={"synchronize_session": False},
        )
