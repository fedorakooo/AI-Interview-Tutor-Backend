"""The texts that AI Processing Worker writes. A report without them still shows its scores and evidence."""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Final
from uuid import UUID

from shared_models.assessment import ReportEvidenceInput, ReportTextsInput, ReportTopicInput
from shared_models.messaging.envelope import EventEnvelope
from shared_models.messaging.report_events import (
    ReportTextsCompleted,
    ReportTextsCompletedPayload,
    ReportTextsFailed,
    ReportTextsFailedPayload,
)

from platform_core.assessment.application.collection import TextRequests
from platform_core.assessment.application.events import InterviewReportReady, InterviewReportReadyPayload
from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork, IReportNotifier
from platform_core.assessment.application.template_topics import get_reference_answers
from platform_core.assessment.domain.assessment import Assessment, AssessmentStatus
from platform_core.assessment.domain.errors import AssessmentNotFoundError
from platform_core.assessment.domain.report import ReportTexts, TopicText
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.training.public import get_session_details

logger = logging.getLogger(__name__)

# The results hold texts about a person, so no queue keeps them longer.
RESULT_LIFETIME: Final = timedelta(days=7)


class FinishReport:
    """Ends the work on a report and tells the person once, also when better texts come afterwards."""

    def __init__(self, notifier: IReportNotifier, clock: Clock) -> None:
        self._notifier = notifier
        self._clock = clock

    async def __call__(self, assessment: Assessment, status: AssessmentStatus, uow: IAssessmentUnitOfWork) -> None:
        is_first = not assessment.is_finished_report
        assessment.finish(status, self._clock())
        await uow.assessments.save(assessment)
        if is_first:
            payload = InterviewReportReadyPayload(assessment_id=assessment.id, session_id=assessment.session_id)
            await uow.outbox.add_event(InterviewReportReady(workspace_id=assessment.workspace_id, payload=payload))
            await self._notifier.report_ready(assessment, uow)
        logger.info("Report finished assessment_id=%s status=%s", assessment.id, status)


class GetTextsInput:
    """What the worker may read: no transcript, no CV and no reference answers."""

    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, assessment_id: UUID) -> ReportTextsInput:
        """Raises AssessmentNotFoundError when nobody needs the texts any more."""
        async with self._unit_of_work() as uow:
            assessment = await uow.assessments.get(assessment_id)
            if assessment is None or not assessment.accepts_texts:
                raise AssessmentNotFoundError()
            details = await uow.assessments.get_details(assessment_id)
            session = await get_session_details(assessment.session_id, uow)
            scores = {item.topic_id: item for item in await uow.assessments.get_scores(assessment_id)}
        if details is None or session is None or session.context is None:
            raise AssessmentNotFoundError()
        return ReportTextsInput(
            assessment_id=assessment.id,
            session_id=assessment.session_id,
            workspace_id=assessment.workspace_id,
            language=session.context.language,
            topics=[
                ReportTopicInput(
                    topic_id=topic.topic_id,
                    skill=scores[topic.topic_id].title,
                    verdict=scores[topic.topic_id].verdict.value,
                    covered=list(topic.covered),
                    missed=list(topic.missed),
                    evidence=[
                        ReportEvidenceInput(
                            level=item.level.value,
                            quotes=list(item.quotes),
                            reasoning=item.reasoning,
                            is_assisted=item.is_assisted,
                            is_skipped=item.is_skipped,
                        )
                        for item in topic.evidence
                    ],
                )
                for topic in details.topics_with_evidence
            ],
        )


class TextResults:
    """The results come more than once, in any order and also after Core has stopped waiting."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IAssessmentUnitOfWork], finish: FinishReport) -> None:
        self._join = join
        self._finish = finish

    def subscription(self, queue: str) -> Subscription:
        return Subscription(
            queue,
            (
                EventHandler("report_texts.completed", ReportTextsCompleted, self.record_texts),
                EventHandler("report_texts.failed", ReportTextsFailed, self.record_failure),
            ),
            message_ttl=RESULT_LIFETIME,
        )

    async def record_texts(self, event: EventEnvelope[ReportTextsCompletedPayload], uow: SqlAlchemyUnitOfWork) -> None:
        own, payload = self._join(uow), event.payload
        assessment = await own.assessments.get(payload.assessment_id, for_update=True)
        if assessment is None or not assessment.accepts_texts:
            return
        details = await own.assessments.get_details(assessment.id)
        session = await get_session_details(assessment.session_id, uow)
        if details is None or session is None or session.context is None:
            return
        texts = ReportTexts(
            summary=payload.texts.summary,
            topics={item.topic_id: TopicText(item.explanation, item.improvement) for item in payload.texts.topics},
            prompt_version=payload.prompt_version,
            model=payload.model,
        )
        if problem := details.find_problem(texts, get_reference_answers(session.context)):
            logger.warning("Report texts are refused assessment_id=%s reason=%s", assessment.id, problem)
            await self._finish(assessment, AssessmentStatus.READY_WITHOUT_NARRATIVE, own)
            return
        await own.assessments.save_details(assessment.id, details.with_texts(texts))
        await self._finish(assessment, AssessmentStatus.READY, own)

    async def record_failure(self, event: EventEnvelope[ReportTextsFailedPayload], uow: SqlAlchemyUnitOfWork) -> None:
        own, payload = self._join(uow), event.payload
        assessment = await own.assessments.get(payload.assessment_id, for_update=True)
        if assessment is None or assessment.status != AssessmentStatus.GENERATING:
            return
        logger.warning("Report texts failed assessment_id=%s error_code=%s", assessment.id, payload.error_code)
        await self._finish(assessment, AssessmentStatus.READY_WITHOUT_NARRATIVE, own)


class FinishOverdueTexts:
    """A step of a background task. It repeats a lost task once and then finishes the report without the texts."""

    def __init__(
        self,
        unit_of_work: Callable[[], IAssessmentUnitOfWork],
        requests: TextRequests,
        finish: FinishReport,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._requests = requests
        self._finish = finish
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            overdue = await uow.assessments.take_due(AssessmentStatus.GENERATING, now)
            if overdue is None:
                return False
            logger.warning("Report texts are overdue assessment_id=%s requests=%s", overdue.id, overdue.requests)
            if overdue.request_texts(now):
                await self._requests.add(overdue, uow)
                await uow.assessments.save(overdue)
            else:
                await self._finish(overdue, AssessmentStatus.READY_WITHOUT_NARRATIVE, uow)
        return True
