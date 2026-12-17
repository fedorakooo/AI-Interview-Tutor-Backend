from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.entities.assessment import Assessment
from src.domain.entities.review_entry import ReviewEntry
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.infrastructure.documents.assessment_document import AssessmentDocument, ReviewEntryDocument
from src.infrastructure.mappers.assessment_mapper import AssessmentMapper
from src.infrastructure.mappers.review_entry_mapper import ReviewEntryMapper
from src.infrastructure.postgres.json_document import storable
from src.infrastructure.postgres.statements import is_erased
from src.infrastructure.postgres.tables import assessment_reviews, assessments


# TEMP(step-5.12): the reports of the old path.
class AssessmentRepository(IAssessmentRepository):
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get(self, session_id: UUID) -> Assessment | None:
        async with self._engine.connect() as connection:
            payload = await connection.scalar(
                select(assessments.c.payload).where(assessments.c.session_id == session_id)
            )
        return AssessmentMapper.to_domain(AssessmentDocument.model_validate(payload)) if payload else None

    async def save(self, assessment: Assessment) -> None:
        payload = AssessmentMapper.to_model(assessment).model_dump(
            mode="json", exclude={"focus": {"__all__": {"review"}}}
        )
        async with self._engine.begin() as connection:
            if await is_erased(connection, assessment.session_id):
                return
            await connection.execute(
                insert(assessments)
                .values(session_id=assessment.session_id, payload=storable(payload))
                .on_conflict_do_nothing(index_elements=[assessments.c.session_id])
            )

    async def add_review(self, session_id: UUID, focus_id: str, entry: ReviewEntry) -> None:
        async with self._engine.begin() as connection:
            if await is_erased(connection, session_id):
                return
            await connection.execute(
                insert(assessment_reviews).values(
                    review_id=entry.review_id,
                    session_id=session_id,
                    focus_id=focus_id,
                    payload=storable(ReviewEntryMapper.to_model(entry).model_dump(mode="json")),
                    created_at=entry.created_at,
                )
            )

    async def list_reviews(self, session_id: UUID) -> dict[str, list[ReviewEntry]]:
        query = (
            select(assessment_reviews.c.focus_id, assessment_reviews.c.payload)
            .where(assessment_reviews.c.session_id == session_id)
            .order_by(assessment_reviews.c.created_at, assessment_reviews.c.id)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(query)).all()
        grouped: dict[str, list[ReviewEntry]] = {}
        for focus_id, payload in rows:
            grouped.setdefault(focus_id, []).append(
                ReviewEntryMapper.to_domain(ReviewEntryDocument.model_validate(payload))
            )
        return grouped
