import logging
from collections.abc import Sequence

from ai_providers import ModelCall
from shared_models.assessment import ReportTextsInput
from shared_models.messaging import (
    ReportTextsCompleted,
    ReportTextsCompletedPayload,
    ReportTextsFailed,
    ReportTextsFailedPayload,
    ReportTextsRequested,
)

from src.application.errors import TaskGoneError, WritingError
from src.application.interfaces import IEventPublisher, IReportSource, IReportWriter, ITaskHandler, WrittenTexts
from src.application.usage import publish_usage

logger = logging.getLogger(__name__)


class WriteReportTexts(ITaskHandler[ReportTextsRequested]):
    """Turns a task into an event with the texts or with the code of the failure."""

    def __init__(self, source: IReportSource, writer: IReportWriter, publisher: IEventPublisher) -> None:
        self._source = source
        self._writer = writer
        self._publisher = publisher

    async def __call__(self, task: ReportTextsRequested, *, is_last_attempt: bool) -> None:
        try:
            report = await self._source.get_input(task.assessment_id)
            written = await self._write(report)
        except TaskGoneError:
            logger.info("Report needs no texts assessment_id=%s", task.assessment_id)
            return
        except Exception as error:
            is_final = isinstance(error, WritingError) and not error.retryable
            if is_final or is_last_attempt:
                await self._publish_failure(task, error)
            if is_final:
                return
            raise
        # Outside of the try block: a broker failure is not a failure of the texts.
        payload = ReportTextsCompletedPayload(
            assessment_id=report.assessment_id,
            texts=written.texts,
            prompt_version=written.prompt_version,
            model=written.model,
        )
        await self._publisher.publish(
            ReportTextsCompleted(correlation_id=report.assessment_id, workspace_id=report.workspace_id, payload=payload)
        )
        logger.info("Report texts are written assessment_id=%s", report.assessment_id)

    async def _write(self, report: ReportTextsInput) -> WrittenTexts:
        try:
            written = await self._writer.write(report)
        except WritingError as error:
            await self._publish_usage(report, error.calls)
            raise
        await self._publish_usage(report, written.calls)
        return written

    async def _publish_usage(self, report: ReportTextsInput, calls: Sequence[ModelCall]) -> None:
        await publish_usage(
            self._publisher,
            calls,
            workspace_id=report.workspace_id,
            correlation_id=report.assessment_id,
            session_id=report.session_id,
        )

    async def _publish_failure(self, task: ReportTextsRequested, error: Exception) -> None:
        code = error.code if isinstance(error, WritingError) else "REPORT_TEXTS_ERROR"
        payload = ReportTextsFailedPayload(assessment_id=task.assessment_id, error_code=code)
        await self._publisher.publish(ReportTextsFailed(correlation_id=task.assessment_id, payload=payload))
        logger.warning("Report texts failed assessment_id=%s code=%s", task.assessment_id, code)
