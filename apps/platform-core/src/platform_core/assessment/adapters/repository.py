from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, case, cast, delete, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.assessment.adapters.models import (
    AssessmentDetailsORM,
    AssessmentFeedbackORM,
    AssessmentORM,
    AssessmentTopicORM,
)
from platform_core.assessment.application.interfaces import FeedbackEntry, IAssessmentRepository, IFeedbackRepository
from platform_core.assessment.domain.assessment import Assessment, AssessmentStatus, Feedback
from platform_core.assessment.domain.report import ReportDetails, TopicDetails
from platform_core.assessment.domain.scoring import TopicScore, Verdict

TOPICS: TypeAdapter[tuple[TopicDetails, ...]] = TypeAdapter(tuple[TopicDetails, ...])
ASSISTED_TOPICS = "$[*] ? (@.evidence[*].is_assisted == true).topic_id"


class AssessmentRepository(IAssessmentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, assessment_id: UUID, *, for_update: bool = False) -> Assessment | None:
        query = select(AssessmentORM).where(AssessmentORM.id == assessment_id)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _to_assessment(row) if row else None

    async def get_by_session(self, session_id: UUID) -> Assessment | None:
        row = await self._session.scalar(select(AssessmentORM).where(AssessmentORM.session_id == session_id))
        return _to_assessment(row) if row else None

    async def find_by_sessions(self, session_ids: Sequence[UUID]) -> dict[UUID, Assessment]:
        rows = await self._session.scalars(select(AssessmentORM).where(AssessmentORM.session_id.in_(session_ids)))
        return {row.session_id: _to_assessment(row) for row in rows}

    async def take_due(self, status: AssessmentStatus, now: datetime) -> Assessment | None:
        row = await self._session.scalar(
            select(AssessmentORM)
            .where(AssessmentORM.status == status, AssessmentORM.due_at <= now)
            .order_by(AssessmentORM.due_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return _to_assessment(row) if row else None

    async def add(self, assessment: Assessment) -> None:
        await self._session.execute(
            insert(AssessmentORM)
            .values(
                id=assessment.id,
                session_id=assessment.session_id,
                workspace_id=assessment.workspace_id,
                user_id=assessment.user_id,
                status=assessment.status,
                due_at=assessment.due_at,
                requests=assessment.requests,
                created_at=assessment.created_at,
            )
            .on_conflict_do_nothing(constraint="uq_assessments_session_id")
        )

    async def save(self, assessment: Assessment) -> None:
        row = await self._session.get_one(AssessmentORM, assessment.id)
        row.status, row.due_at, row.requests = assessment.status, assessment.due_at, assessment.requests
        row.overall_score, row.is_partial = assessment.overall_score, assessment.is_partial
        row.template_version, row.algorithm_version = assessment.template_version, assessment.algorithm_version
        row.failure_code, row.finished_at = assessment.failure_code, assessment.finished_at
        await self._session.flush()

    async def add_scores(self, assessment_id: UUID, scores: Sequence[TopicScore]) -> None:
        self._session.add_all(
            AssessmentTopicORM(
                assessment_id=assessment_id,
                topic_id=item.topic_id,
                position=position,
                title=item.title,
                required=item.required,
                weight=item.weight,
                verdict=item.verdict,
            )
            for position, item in enumerate(scores)
        )
        await self._session.flush()

    async def get_scores(self, assessment_id: UUID) -> list[TopicScore]:
        rows = await self._session.scalars(
            select(AssessmentTopicORM)
            .where(AssessmentTopicORM.assessment_id == assessment_id)
            .order_by(AssessmentTopicORM.position)
        )
        return [_to_score(row) for row in rows]

    async def find_scores(self, assessment_ids: Sequence[UUID]) -> dict[UUID, list[TopicScore]]:
        rows = await self._session.scalars(
            select(AssessmentTopicORM)
            .where(AssessmentTopicORM.assessment_id.in_(assessment_ids))
            .order_by(AssessmentTopicORM.assessment_id, AssessmentTopicORM.position)
        )
        scores: dict[UUID, list[TopicScore]] = {}
        for row in rows:
            scores.setdefault(row.assessment_id, []).append(_to_score(row))
        return scores

    async def find_assisted_topics(self, assessment_ids: Sequence[UUID]) -> dict[UUID, frozenset[str]]:
        # The quotes and the texts lie in the same column, so the database takes out only the ids.
        topic_ids = func.jsonb_path_query_array(
            AssessmentDetailsORM.topics, cast(ASSISTED_TOPICS, JSONPATH), type_=JSONB
        )
        rows = await self._session.execute(
            select(AssessmentDetailsORM.assessment_id, topic_ids).where(
                AssessmentDetailsORM.assessment_id.in_(assessment_ids)
            )
        )
        return {assessment_id: frozenset(found) for assessment_id, found in rows}

    async def get_details(self, assessment_id: UUID) -> ReportDetails | None:
        row = await self._session.get(AssessmentDetailsORM, assessment_id, populate_existing=True)
        if row is None:
            return None
        return _to_details(row)

    async def find_details(self, assessment_ids: Sequence[UUID]) -> dict[UUID, ReportDetails]:
        rows = await self._session.scalars(
            select(AssessmentDetailsORM).where(AssessmentDetailsORM.assessment_id.in_(assessment_ids))
        )
        return {row.assessment_id: _to_details(row) for row in rows}

    async def save_details(self, assessment_id: UUID, details: ReportDetails) -> None:
        await self._session.merge(
            AssessmentDetailsORM(
                assessment_id=assessment_id,
                summary=details.summary,
                topics=TOPICS.dump_python(details.topics, mode="json"),
                prompt_version=details.prompt_version,
                model=details.model,
            )
        )
        await self._session.flush()

    async def erase_person(self, user_id: UUID, now: datetime) -> None:
        await self._erase(AssessmentORM.user_id == user_id, now, "ACCOUNT_DELETED", {"user_id": None})

    async def erase_texts(self, session_ids: Sequence[UUID], now: datetime) -> None:
        await self._erase(AssessmentORM.session_id.in_(session_ids), now, "TEXTS_ERASED", {})

    async def _erase(
        self, condition: ColumnElement[bool], now: datetime, failure_code: str, changes: dict[str, Any]
    ) -> None:
        own = select(AssessmentORM.id).where(condition)
        options: dict[str, Any] = {"synchronize_session": False}
        # The lock comes first, so a result that is being stored now is deleted too.
        await self._session.execute(own.with_for_update())
        await self._session.execute(
            delete(AssessmentFeedbackORM).where(AssessmentFeedbackORM.assessment_id.in_(own)), execution_options=options
        )
        await self._session.execute(
            delete(AssessmentDetailsORM).where(AssessmentDetailsORM.assessment_id.in_(own)), execution_options=options
        )
        is_collecting = AssessmentORM.status == AssessmentStatus.COLLECTING
        is_generating = AssessmentORM.status == AssessmentStatus.GENERATING
        await self._session.execute(
            update(AssessmentORM)
            .where(condition)
            .values(
                **changes,
                status=case(
                    (is_collecting, AssessmentStatus.FAILED.value),
                    (is_generating, AssessmentStatus.READY_WITHOUT_NARRATIVE.value),
                    else_=AssessmentORM.status,
                ),
                failure_code=case((is_collecting, failure_code), else_=AssessmentORM.failure_code),
                due_at=None,
                finished_at=func.coalesce(AssessmentORM.finished_at, now),
            ),
            execution_options=options,
        )


class FeedbackRepository(IFeedbackRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, feedback: Feedback) -> UUID:
        changes = {
            "comment": feedback.comment,
            "transcript_access_granted": feedback.transcript_access_granted,
            "created_at": feedback.created_at,
        }
        stored = await self._session.execute(
            insert(AssessmentFeedbackORM)
            .values(id=feedback.id, assessment_id=feedback.assessment_id, user_id=feedback.user_id, **changes)
            .on_conflict_do_update(constraint="uq_assessment_feedback_assessment_id", set_=changes)
            .returning(AssessmentFeedbackORM.id)
        )
        return stored.scalar_one()

    async def get(self, feedback_id: UUID) -> FeedbackEntry | None:
        found = await self._session.execute(
            select(AssessmentFeedbackORM, AssessmentORM)
            .join(AssessmentORM, AssessmentORM.id == AssessmentFeedbackORM.assessment_id)
            .where(AssessmentFeedbackORM.id == feedback_id)
        )
        row = found.one_or_none()
        return FeedbackEntry(_to_feedback(row[0]), _to_assessment(row[1])) if row else None

    async def get_by_assessment(self, assessment_id: UUID) -> Feedback | None:
        row = await self._session.scalar(
            select(AssessmentFeedbackORM).where(AssessmentFeedbackORM.assessment_id == assessment_id)
        )
        return _to_feedback(row) if row else None

    async def find(self, *, limit: int, offset: int) -> tuple[list[FeedbackEntry], int]:
        total = await self._session.scalar(select(func.count()).select_from(AssessmentFeedbackORM))
        rows = await self._session.execute(
            select(AssessmentFeedbackORM, AssessmentORM)
            .join(AssessmentORM, AssessmentORM.id == AssessmentFeedbackORM.assessment_id)
            .order_by(AssessmentFeedbackORM.created_at.desc(), AssessmentFeedbackORM.id)
            .offset(offset)
            .limit(limit)
        )
        return [FeedbackEntry(_to_feedback(row[0]), _to_assessment(row[1])) for row in rows], total or 0


def _to_assessment(row: AssessmentORM) -> Assessment:
    return Assessment(
        id=row.id,
        session_id=row.session_id,
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        created_at=row.created_at,
        status=AssessmentStatus(row.status),
        due_at=row.due_at,
        requests=row.requests,
        overall_score=row.overall_score,
        is_partial=row.is_partial,
        template_version=row.template_version,
        algorithm_version=row.algorithm_version,
        failure_code=row.failure_code,
        finished_at=row.finished_at,
    )


def _to_details(row: AssessmentDetailsORM) -> ReportDetails:
    return ReportDetails(
        summary=row.summary,
        topics=TOPICS.validate_python(row.topics),
        prompt_version=row.prompt_version,
        model=row.model,
    )


def _to_score(row: AssessmentTopicORM) -> TopicScore:
    return TopicScore(row.topic_id, row.title, row.required, row.weight, Verdict(row.verdict))


def _to_feedback(row: AssessmentFeedbackORM) -> Feedback:
    return Feedback(
        id=row.id,
        assessment_id=row.assessment_id,
        user_id=row.user_id,
        comment=row.comment,
        transcript_access_granted=row.transcript_access_granted,
        created_at=row.created_at,
    )
