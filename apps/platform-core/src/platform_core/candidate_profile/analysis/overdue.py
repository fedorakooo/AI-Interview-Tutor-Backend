import logging
from collections.abc import Callable
from datetime import UTC, datetime

from platform_core.candidate_profile.documents.use_cases import AnalysisRequests
from platform_core.candidate_profile.policies import ANALYSIS_TIMEOUT, ANALYSIS_TIMEOUT_CODE, MAX_ANALYSIS_REPEATS
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork

logger = logging.getLogger(__name__)

BATCH_SIZE = 100


class RepeatOverdueAnalyses:
    """Sends a CV without a result to the worker again and gives it up after the last repeat."""

    def __init__(self, unit_of_work: Callable[[], CandidateProfileUnitOfWork], requests: AnalysisRequests) -> None:
        self._unit_of_work = unit_of_work
        self._requests = requests

    async def __call__(self) -> bool:
        now = datetime.now(UTC)
        async with self._unit_of_work() as uow:
            overdue = await uow.cvs.take_overdue(now - ANALYSIS_TIMEOUT, BATCH_SIZE)
            for cv in overdue:
                if cv.analysis_repeats < MAX_ANALYSIS_REPEATS:
                    cv.analysis_repeats += 1
                    cv.analysis_requested_at = now
                    await self._requests.add(cv, uow)
                else:
                    cv.fail(ANALYSIS_TIMEOUT_CODE)
                await uow.cvs.save(cv)
                logger.warning(
                    "CV analysis is overdue cv_id=%s repeats=%s status=%s", cv.id, cv.analysis_repeats, cv.status
                )
        return len(overdue) == BATCH_SIZE
