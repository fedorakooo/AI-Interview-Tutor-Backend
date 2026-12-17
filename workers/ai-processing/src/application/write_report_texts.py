import logging
from collections.abc import Sequence

from ai_providers import ModelCall
from shared_models.assessment import ReportTextsInput
from shared_models.messaging import (
    ModelUsageRecorded,
    ModelUsageRecordedPayload,
    ReportTextsCompleted,
    ReportTextsCompletedPayload,
    ReportTextsFailed,
    ReportTextsFailedPayload,
    ReportTextsRequested,
)

from src.application.errors import ReportGoneError, ReportTextsError
from src.application.interfaces import IEventPublisher, IReportSource, IReportWriter, WrittenTexts

logger = logging.getLogger(__name__)


class WriteReportTexts:
    """Turns a task into an event with the texts or with the code of the failure."""

    def __init__(self, source: IReportSource, writer: IReportWriter, publisher: IEventPublisher) -> None:
        self._source = source
        self._writer = writer
        self._publisher = publisher

    async def __call__(self, task: ReportTextsRequested, *, is_last_attempt: bool) -> None:
        """Raises the error when the task can be repeated. The failure is published only when it is final."""
        try:
            report = await self._source.get_input(task.assessment_id)
            written = await self._write(report)
        except ReportGoneError:
            logger.info("Report needs no texts assessment_id=%s", task.assessment_id)
            return
        except Exception as error:
            is_final = isinstance(error, ReportTextsError) and not error.retryable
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
        except ReportTextsError as error:
            await self._publish_usage(report, error.calls)
            raise
        await self._publish_usage(report, written.calls)
        return written

    async def _publish_usage(self, report: ReportTextsInput, calls: Sequence[ModelCall]) -> None:
        """Core adds it to the cost of the interview."""
        for call in calls:
            await self._publisher.publish(
                ModelUsageRecorded(
                    correlation_id=report.assessment_id,
                    workspace_id=report.workspace_id,
                    payload=ModelUsageRecordedPayload(
                        session_id=report.session_id,
                        agent=call.agent,
                        provider=call.provider,
                        model=call.model,
                        input_tokens=call.input_tokens,
                        output_tokens=call.output_tokens,
                    ),
                )
            )

    async def _publish_failure(self, task: ReportTextsRequested, error: Exception) -> None:
        code = error.code if isinstance(error, ReportTextsError) else "REPORT_TEXTS_ERROR"
        payload = ReportTextsFailedPayload(assessment_id=task.assessment_id, error_code=code)
        await self._publisher.publish(ReportTextsFailed(correlation_id=task.assessment_id, payload=payload))
        logger.warning("Report texts failed assessment_id=%s code=%s", task.assessment_id, code)
