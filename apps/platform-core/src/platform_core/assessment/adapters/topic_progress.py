from uuid import UUID

from platform_core.assessment.adapters.unit_of_work import AssessmentUnitOfWork
from platform_core.assessment.application.progress import read_progress
from platform_core.assessment.domain.progress import TopicProgress
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


async def get_topic_progress(workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> list[TopicProgress]:
    """Return the results of one person by topic, the topics of the latest interview first. Check no access.

    The scores are in Core, so Interview Runtime is not asked.
    """
    return await read_progress(workspace_id, user_id, AssessmentUnitOfWork.sharing(uow))
