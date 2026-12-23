from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities.cv_document import CvDocument
from src.domain.interfaces.database.repositories.cv_document_repository import ICvDocumentRepository
from src.infrastructure.postgres.schemas.cv_document import CvDocumentORM

ENTER_PERSONAL_WORKSPACE = text(
    "SELECT set_config('app.workspace_id', id::text, true) FROM workspaces"
    " WHERE owner_user_id = :user_id AND kind = 'personal'"
)


class CvDocumentPostgresRepository(ICvDocumentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_by_user_id(self, user_id: UUID) -> list[CvDocument]:
        """TEMP(step-5.12): read the personal CVs only. Row-level security of Platform Core shows one workspace."""
        await self._session.execute(ENTER_PERSONAL_WORKSPACE, {"user_id": user_id})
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
