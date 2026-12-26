from collections.abc import Collection, Sequence
from datetime import datetime
from uuid import UUID, uuid4

from contracts.interview import InterviewLevel
from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.knowledge.entities import EvidenceSource, Result, SkillEvidence
from platform_core.knowledge.interfaces import IProfileRepository
from platform_core.knowledge.models import KnowledgeProfileORM, SkillEvidenceORM, SkillORM


class ProfileRepository(IProfileRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def replace_evidence(
        self, workspace_id: UUID, user_id: UUID, session_id: UUID, evidence: Sequence[SkillEvidence], now: datetime
    ) -> None:
        await self._session.execute(delete(SkillEvidenceORM).where(SkillEvidenceORM.session_id == session_id))
        if not evidence:
            return
        profile_id = await self._get_profile_id(workspace_id, user_id, now)
        skill_ids = await self._get_skill_ids(profile_id, {item.skill_key for item in evidence})
        await self._session.execute(
            insert(SkillEvidenceORM),
            [
                {
                    "session_id": session_id,
                    "topic_id": item.topic_id,
                    "skill_id": skill_ids[item.skill_key],
                    "title": item.title,
                    "result": item.result,
                    "is_assisted": item.is_assisted,
                    "source": item.source,
                    "interview_level": item.interview_level,
                    "checked_at": item.checked_at,
                    "algorithm_version": item.algorithm_version,
                }
                for item in evidence
            ],
        )

    async def find_evidence(self, workspace_id: UUID, user_id: UUID) -> list[SkillEvidence]:
        rows = await self._session.execute(
            select(SkillEvidenceORM, SkillORM.key)
            .join(SkillORM, SkillORM.id == SkillEvidenceORM.skill_id)
            .join(KnowledgeProfileORM, KnowledgeProfileORM.id == SkillORM.profile_id)
            .where(KnowledgeProfileORM.workspace_id == workspace_id, KnowledgeProfileORM.user_id == user_id)
        )
        return [
            SkillEvidence(
                session_id=row.session_id,
                topic_id=row.topic_id,
                skill_key=key,
                title=row.title,
                result=Result(row.result),
                is_assisted=row.is_assisted,
                source=EvidenceSource(row.source),
                interview_level=InterviewLevel(row.interview_level),
                checked_at=row.checked_at,
                algorithm_version=row.algorithm_version,
            )
            for row, key in rows
        ]

    async def delete_empty(self, workspace_id: UUID) -> None:
        is_empty = ~exists().where(SkillORM.profile_id == KnowledgeProfileORM.id)
        # The lock makes the second statement see the skills that a parallel transaction has just added. A locked
        # profile is getting skills now, and waiting for it could end with a deadlock.
        found = await self._session.scalars(
            select(KnowledgeProfileORM.id)
            .where(KnowledgeProfileORM.workspace_id == workspace_id, is_empty)
            .order_by(KnowledgeProfileORM.id)
            .with_for_update(skip_locked=True)
        )
        await self._session.execute(
            delete(KnowledgeProfileORM).where(KnowledgeProfileORM.id.in_(found.all()), is_empty)
        )

    async def _get_profile_id(self, workspace_id: UUID, user_id: UUID, now: datetime) -> UUID:
        query = insert(KnowledgeProfileORM).values(
            id=uuid4(), workspace_id=workspace_id, user_id=user_id, created_at=now
        )
        # The update changes nothing. It locks a known profile, so ``delete_empty`` cannot delete it now.
        found = await self._session.scalars(
            query.on_conflict_do_update(
                index_elements=["workspace_id", "user_id"], set_={"user_id": query.excluded.user_id}
            ).returning(KnowledgeProfileORM.id)
        )
        return found.one()

    async def _get_skill_ids(self, profile_id: UUID, keys: Collection[str]) -> dict[str, UUID]:
        query = insert(SkillORM).values([{"id": uuid4(), "profile_id": profile_id, "key": key} for key in sorted(keys)])
        # The update changes nothing. It locks a known skill, so the end of an older interview cannot delete it now.
        rows = await self._session.execute(
            query.on_conflict_do_update(
                index_elements=["profile_id", "key"], set_={"key": query.excluded.key}
            ).returning(SkillORM.key, SkillORM.id)
        )
        return {key: skill_id for key, skill_id in rows}
