from uuid import UUID

from platform_core.candidate_profile.entities import CvDocument
from platform_core.candidate_profile.policies import build_user_prefix
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


def build_export_key(user_id: UUID, export_id: UUID) -> str:
    """The cleanup of the files without a CV deletes the export after a day at the latest."""
    return f"{build_user_prefix(user_id)}exports/{export_id}.zip"


async def find_cvs(workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> list[CvDocument]:
    """Return the newest first. The caller has checked the access to the workspace."""
    return await CandidateProfileUnitOfWork.sharing(uow).cvs.find(workspace_id, user_id)


async def forget_file(object_key: str, uow: SqlAlchemyUnitOfWork) -> None:
    """Delete the file after the transaction, also when the storage is out of reach now."""
    await CandidateProfileUnitOfWork.sharing(uow).file_deletions.add(object_key)
