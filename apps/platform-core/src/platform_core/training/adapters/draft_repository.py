from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.training.adapters.models import DraftAttemptORM, InterviewDraftORM
from platform_core.training.application.content import TemplateContent
from platform_core.training.application.interfaces import Draft, IDraftAttemptRepository, IInterviewDraftRepository
from platform_core.training.domain.interview_draft import InterviewDraft


class InterviewDraftRepository(IInterviewDraftRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, workspace_id: UUID, user_id: UUID, draft_id: UUID) -> Draft | None:
        row = await self._session.scalar(
            select(InterviewDraftORM).where(
                InterviewDraftORM.id == draft_id,
                InterviewDraftORM.workspace_id == workspace_id,
                InterviewDraftORM.user_id == user_id,
            )
        )
        if row is None:
            return None
        return InterviewDraft(
            id=row.id,
            workspace_id=row.workspace_id,
            user_id=row.user_id,
            content=TemplateContent.model_validate(row.content),
            created_at=row.created_at,
            expires_at=row.expires_at,
            topic_reasons=row.topic_reasons,
        )

    async def add(self, draft: Draft) -> None:
        self._session.add(
            InterviewDraftORM(
                id=draft.id,
                workspace_id=draft.workspace_id,
                user_id=draft.user_id,
                content=draft.content.model_dump(mode="json"),
                created_at=draft.created_at,
                expires_at=draft.expires_at,
                topic_reasons=draft.topic_reasons,
            )
        )
        await self._session.flush()

    async def delete(self, draft_id: UUID) -> None:
        await self._session.execute(delete(InterviewDraftORM).where(InterviewDraftORM.id == draft_id))

    async def delete_expired(self, now: datetime) -> None:
        await self._session.execute(delete(InterviewDraftORM).where(InterviewDraftORM.expires_at <= now))


class DraftAttemptRepository(IDraftAttemptRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_latest(self, user_id: UUID, *, since: datetime, skip: int) -> datetime | None:
        found: datetime | None = await self._session.scalar(
            select(DraftAttemptORM.attempted_at)
            .where(DraftAttemptORM.user_id == user_id, DraftAttemptORM.attempted_at > since)
            .order_by(DraftAttemptORM.attempted_at.desc())
            .offset(skip)
            .limit(1)
        )
        return found

    async def add(self, user_id: UUID, attempted_at: datetime) -> None:
        self._session.add(DraftAttemptORM(id=uuid4(), user_id=user_id, attempted_at=attempted_at))
        await self._session.flush()

    async def delete_before(self, moment: datetime) -> None:
        await self._session.execute(delete(DraftAttemptORM).where(DraftAttemptORM.attempted_at <= moment))
