import logging

from shared_models.messaging.cv_events import (
    CvAnalysisCompleted,
    CvAnalysisCompletedPayload,
    CvAnalysisFailed,
    CvAnalysisFailedPayload,
)
from shared_models.messaging.envelope import EventEnvelope

from platform_core.candidate_profile.policies import RESULT_LIFETIME
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription

logger = logging.getLogger(__name__)


def create_results_subscription(queue: str) -> Subscription:
    return Subscription(
        queue,
        (
            EventHandler("cv_analysis.completed", CvAnalysisCompleted, record_completed),
            EventHandler("cv_analysis.failed", CvAnalysisFailed, record_failed),
        ),
        message_ttl=RESULT_LIFETIME,
    )


async def record_completed(event: EventEnvelope[CvAnalysisCompletedPayload], uow: SqlAlchemyUnitOfWork) -> None:
    """The result of a deleted CV is dropped, so its data does not come back."""
    own = CandidateProfileUnitOfWork.sharing(uow)
    correlation_id, data = event.payload.correlation_id, event.payload.cv.model_dump(mode="json")
    cv = await own.cvs.get_by_correlation_id(correlation_id, for_update=True)
    if cv is None:
        await own.legacy_results.complete(correlation_id, data, event.schema_version)
    elif cv.complete(data, event.schema_version):
        await own.cvs.save(cv)
        logger.info("CV analyzed cv_id=%s", cv.id)


async def record_failed(event: EventEnvelope[CvAnalysisFailedPayload], uow: SqlAlchemyUnitOfWork) -> None:
    own = CandidateProfileUnitOfWork.sharing(uow)
    correlation_id, error_code = event.payload.correlation_id, event.payload.error_code
    cv = await own.cvs.get_by_correlation_id(correlation_id, for_update=True)
    if cv is None:
        await own.legacy_results.fail(correlation_id, error_code)
    elif cv.fail(error_code):
        await own.cvs.save(cv)
        logger.warning("CV was not analyzed cv_id=%s error_code=%s", cv.id, error_code)
