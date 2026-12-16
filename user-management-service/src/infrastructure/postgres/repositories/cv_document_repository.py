from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities.cv_document import CvDocument
from src.domain.interfaces.database.repositories.cv_document_repository import ICvDocumentRepository
from src.infrastructure.postgres.schemas.cv_document import CvDocumentORM


class CvDocumentPostgresRepository(ICvDocumentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_by_user_id(self, user_id: UUID) -> list[CvDocument]:
        rows = await self._session.scalars(
            select(CvDocumentORM).where(CvDocumentORM.user_id == user_id).order_by(CvDocumentORM.created_at.desc())
        )
        return [
            CvDocument(
                id=row.id,
                correlation_id=row.correlation_id,
                status=row.status,
                original_filename=row.original_filename,
                created_at=row.created_at,
            )
            for row in rows
        ]
