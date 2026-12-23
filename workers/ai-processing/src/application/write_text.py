import logging
from uuid import UUID

from ai_providers import ModelCall
from shared_models.messaging import (
    TextCompleted,
    TextCompletedPayload,
    TextFailed,
    TextFailedPayload,
    TextRequested,
    TextTaskInput,
)

from src.application.errors import TaskGoneError, WritingError
from src.application.interfaces import IEventPublisher, ITaskHandler, ITextSource, ITextWriter, WrittenText
from src.application.usage import publish_usage

logger = logging.getLogger(__name__)


class WriteText(ITaskHandler[TextRequested]):
    """Writes one text by the instructions of the module of Core that asked for it."""

    def __init__(self, source: ITextSource, writer: ITextWriter, publisher: IEventPublisher) -> None:
        self._source = source
        self._writer = writer
        self._publisher = publisher

    async def __call__(self, task: TextRequested, *, is_last_attempt: bool) -> None:
        try:
            given = await self._source.get_text_task(task.task_id)
            written = await self._write(given)
        except TaskGoneError:
            logger.info("Nobody needs the text task_id=%s", task.task_id)
            return
        except Exception as error:
            is_final = isinstance(error, WritingError) and not error.retryable
            if is_final or is_last_attempt:
                await self._publish_failure(task.task_id, error)
            if is_final:
                return
            raise
        # Outside of the try block: a broker failure is not a failure of the text.
        payload = TextCompletedPayload(
            task_id=given.task_id, text=written.text, prompt_version=given.prompt_version, model=written.model
        )
        await self._publisher.publish(
            TextCompleted(correlation_id=given.task_id, workspace_id=given.workspace_id, payload=payload)
        )
        logger.info("Text is written task_id=%s", given.task_id)

    async def _write(self, given: TextTaskInput) -> WrittenText:
        try:
            written = await self._writer.write(given)
        except WritingError as error:
            await self._publish_usage(given, error.calls)
            raise
        await self._publish_usage(given, written.calls)
        return written

    async def _publish_usage(self, given: TextTaskInput, calls: tuple[ModelCall, ...]) -> None:
        await publish_usage(
            self._publisher, calls, workspace_id=given.workspace_id, correlation_id=given.task_id, session_id=None
        )

    async def _publish_failure(self, task_id: UUID, error: Exception) -> None:
        code = error.code if isinstance(error, WritingError) else "TEXT_ERROR"
        payload = TextFailedPayload(task_id=task_id, error_code=code)
        await self._publisher.publish(TextFailed(correlation_id=task_id, payload=payload))
        logger.warning("Text failed task_id=%s code=%s", task_id, code)
