from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.interfaces.database.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.database.repositories.notification_preference_repository import (
    INotificationPreferenceRepository,
)
from src.domain.interfaces.database.repositories.organization_repository import IOrganizationRepository
from src.domain.interfaces.database.repositories.user_cv_upload_repository import IUserCVUploadRepository
from src.domain.interfaces.database.repositories.user_repository import IUserRepository
from src.domain.interfaces.database.repositories.vacancy_repository import IVacancyRepository
from src.domain.interfaces.database.uow import IUnitOfWork


class SqlAlchemyUnitOfWork(IUnitOfWork):
    """SQLAlchemy implementation of the UnitOfWork pattern."""

    def __init__(
        self,
        session: AsyncSession,
        user_repository: IUserRepository,
        user_cv_upload_repository: IUserCVUploadRepository,
        organization_repository: IOrganizationRepository,
        vacancy_repository: IVacancyRepository,
        assessment_repository: IAssessmentRepository,
        notification_preference_repository: INotificationPreferenceRepository,
    ):
        self._session = session
        self._user_repository = user_repository
        self._user_cv_upload_repository = user_cv_upload_repository
        self._organization_repository = organization_repository
        self._vacancy_repository = vacancy_repository
        self._assessment_repository = assessment_repository
        self._notification_preference_repository = notification_preference_repository

    async def __aenter__(self) -> "SqlAlchemyUnitOfWork":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is None:
                await self.commit()
            else:
                await self.rollback()
        finally:
            await self._session.close()

    async def commit(self) -> None:
        try:
            await self._session.commit()
        except Exception:
            await self.rollback()
            raise

    async def rollback(self) -> None:
        await self._session.rollback()

    @property
    def user_repository(self) -> IUserRepository:
        return self._user_repository

    @property
    def user_cv_upload_repository(self) -> IUserCVUploadRepository:
        return self._user_cv_upload_repository

    @property
    def organization_repository(self) -> IOrganizationRepository:
        return self._organization_repository

    @property
    def vacancy_repository(self) -> IVacancyRepository:
        return self._vacancy_repository

    @property
    def assessment_repository(self) -> IAssessmentRepository:
        return self._assessment_repository

    @property
    def notification_preference_repository(self) -> INotificationPreferenceRepository:
        return self._notification_preference_repository
