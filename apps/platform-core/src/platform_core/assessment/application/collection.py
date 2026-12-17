"""From the end of an interview to a report with scores. The texts of the report come later."""

import logging
from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid5

from shared_models.messaging.envelope import EventEnvelope
from shared_models.messaging.interview_events import (
    InterviewAbandoned,
    InterviewAbandonedPayload,
    InterviewCompleted,
    InterviewCompletedPayload,
)
from shared_models.messaging.report_events import ReportTextsRequested

from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork, IInterviewResults
from platform_core.assessment.application.template_topics import get_reference_answers, get_topics
from platform_core.assessment.domain.assessment import MAX_UNKNOWN_SESSION_REQUESTS, Assessment, AssessmentStatus
from platform_core.assessment.domain.errors import (
    InconsistentResultError,
    RuntimeUnavailableError,
    SessionResultNotFoundError,
)
from platform_core.assessment.domain.report import assess
from platform_core.assessment.domain.scoring import compute_overall
from platform_core.assessment.domain.session_result import SessionResult
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.training.public import get_session_details

logger = logging.getLogger(__name__)


class FinishedInterviews:
    """Notes that a session needs a report. The handler runs in a transaction, so Runtime is asked later."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IAssessmentUnitOfWork], clock: Clock) -> None:
        self._join = join
        self._clock = clock

    def subscription(self, queue: str) -> Subscription:
        return Subscription(
            queue,
            (
                EventHandler("interview.completed", InterviewCompleted, self.record),
                EventHandler("interview.abandoned", InterviewAbandoned, self.record),
            ),
        )

    async def record(
        self, event: EventEnvelope[InterviewCompletedPayload | InterviewAbandonedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        """Both endings are treated alike, because only the assessed answers decide what the report holds."""
        session = await get_session_details(event.payload.session_id, uow)
        if session is None or session.user_id is None:
            logger.info("No report for an erased interview session session_id=%s", event.payload.session_id)
            return
        now = self._clock()
        await self._join(uow).assessments.add(
            Assessment(
                session_id=session.id,
                workspace_id=session.workspace_id,
                user_id=session.user_id,
                created_at=now,
                due_at=now,
            )
        )


class TextRequests:
    def __init__(self, queue: str) -> None:
        self._queue = queue

    async def add(self, assessment: Assessment, uow: IAssessmentUnitOfWork) -> None:
        """The outbox drops a repeated id, so every request has its own one."""
        message_id = uuid5(assessment.id, f"texts:{assessment.requests}")
        await uow.outbox.add_task(self._queue, ReportTextsRequested(assessment_id=assessment.id), message_id)


class CollectResults:
    """A step of a background task. It asks Runtime for one ended session and stores the scores.

    No transaction is open during the request. The next attempt is planned before it, so after a crash or while Runtime
    is down the report is only late.
    """

    def __init__(
        self,
        unit_of_work: Callable[[], IAssessmentUnitOfWork],
        interviews: IInterviewResults,
        requests: TextRequests,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._interviews = interviews
        self._requests = requests
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            due = await uow.assessments.take_due(AssessmentStatus.COLLECTING, self._clock())
            if due is None:
                return False
            due.plan_retry(self._clock())
            await uow.assessments.save(due)
        try:
            result = await self._interviews.get(due.session_id)
        except RuntimeUnavailableError as error:
            logger.warning(
                "Session result is not available session_id=%s requests=%s reason=%s",
                due.session_id,
                due.requests,
                error,
            )
        except SessionResultNotFoundError:
            logger.warning("Session result is unknown session_id=%s requests=%s", due.session_id, due.requests)
            if due.requests >= MAX_UNKNOWN_SESSION_REQUESTS:
                await self._fail(due.id, "SESSION_RESULT_NOT_FOUND")
        else:
            await self._store(due.id, result)
        return True

    async def _store(self, assessment_id: UUID, result: SessionResult) -> None:
        now = self._clock()
        async with self._unit_of_work() as uow:
            assessment = await self._get_waiting(assessment_id, uow)
            if assessment is None:
                return
            try:
                await self._assess(assessment, result, uow, now)
            except InconsistentResultError as error:
                logger.error("Report was not created assessment_id=%s reason=%s", assessment_id, error)
                assessment.finish(AssessmentStatus.FAILED, now, "INCONSISTENT_RESULT")
            await uow.assessments.save(assessment)
        logger.info("Interview assessed assessment_id=%s status=%s", assessment_id, assessment.status)

    async def _assess(
        self, assessment: Assessment, result: SessionResult, uow: IAssessmentUnitOfWork, now: datetime
    ) -> None:
        """Everything that can fail runs before the first write."""
        session = await get_session_details(assessment.session_id, uow)
        if session is None or session.context is None:
            raise InconsistentResultError(assessment.session_id, "The session has no context")
        context = session.context
        if (result.session_id, result.template_version) != (session.id, context.template_version):
            raise InconsistentResultError(assessment.session_id, "The result belongs to another session or template")
        scores, details = assess(get_topics(context), result, context.language, get_reference_answers(context))
        if not result.evidence:
            assessment.finish(AssessmentStatus.NOT_ASSESSED, now)
            return
        assessment.set_scores(compute_overall(scores), result.template_version)
        assessment.request_texts(now)
        await uow.assessments.add_scores(assessment.id, scores)
        await uow.assessments.save_details(assessment.id, details)
        await self._requests.add(assessment, uow)

    async def _fail(self, assessment_id: UUID, code: str) -> None:
        async with self._unit_of_work() as uow:
            assessment = await self._get_waiting(assessment_id, uow)
            if assessment is not None:
                assessment.finish(AssessmentStatus.FAILED, self._clock(), code)
                await uow.assessments.save(assessment)

    @staticmethod
    async def _get_waiting(assessment_id: UUID, uow: IAssessmentUnitOfWork) -> Assessment | None:
        """Another instance may have stored the result while this one waited for its own answer."""
        assessment = await uow.assessments.get(assessment_id, for_update=True)
        return assessment if assessment and assessment.status == AssessmentStatus.COLLECTING else None
