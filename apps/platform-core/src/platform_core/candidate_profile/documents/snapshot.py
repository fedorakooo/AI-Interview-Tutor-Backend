from uuid import UUID

from shared_models.cv.cv_data import CVData
from shared_models.interview import CvSnapshot, CvSnapshotExperience

from platform_core.candidate_profile.entities import CvStatus
from platform_core.candidate_profile.errors import CvConsentRequiredError, CvNotFoundError, CvNotReadyError
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.identity.public import ConsentKind, has_current_consent
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


async def get_cv_snapshot(cv_id: UUID, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> CvSnapshot:
    """Copy what an interview needs from a CV, in the transaction of the caller, who has checked the access before.

    The copy has no name and no contacts. The interview sends it to the AI provider, so the consent must be current: a
    CV from the old route has none. A CV of another person or workspace looks missing.
    """
    cv = await CandidateProfileUnitOfWork.sharing(uow).cvs.get(workspace_id, user_id, cv_id)
    if cv is None:
        raise CvNotFoundError()
    if not await has_current_consent(user_id, ConsentKind.CV_AI_PROVIDER, uow):
        raise CvConsentRequiredError()
    if cv.status != CvStatus.COMPLETED:
        raise CvNotReadyError()
    return to_snapshot(CVData.model_validate(cv.data))


def to_snapshot(data: CVData) -> CvSnapshot:
    return CvSnapshot(
        specialization=data.specialization,
        skills=[item.name for item in data.skills or []],
        experience=[
            CvSnapshotExperience(role=item.role, company=item.company, technologies=item.technologies)
            for item in data.experience or []
        ],
    )
