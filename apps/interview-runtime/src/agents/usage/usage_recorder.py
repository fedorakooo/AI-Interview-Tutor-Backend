from collections.abc import Callable
from datetime import datetime
from uuid import uuid4

from ai_providers import IUsageRecorder, LogUsageRecorder, ModelCall

from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.domain.interfaces.messaging.model_usage_sink import IModelUsageSink
from src.domain.services.core_event_builder import CoreEventBuilder
from src.domain.value_objects.model_operation import ModelOperation


class UsageRecorder(IUsageRecorder):
    def __init__(self, sink: IModelUsageSink, clock: Callable[[], datetime]) -> None:
        self._sink = sink
        self._clock = clock
        self._log = LogUsageRecorder()

    def record(self, call: ModelCall) -> None:
        self._log.record(call)
        operation = ModelOperation.parse(call.operation_id)
        if operation is None or operation.workspace_id is None:
            return
        self._sink.add(
            ModelUsageRecorded(
                # Two calls of one operation, also on two instances, both cost money. An id that is computed from the
                # operation would make them one, so every call gets its own id once, and only its message is repeated.
                event_id=uuid4(),
                occurred_at=self._clock(),
                correlation_id=CoreEventBuilder.correlation_id(operation.session_id),
                workspace_id=operation.workspace_id,
                session_id=operation.session_id,
                agent=call.agent,
                provider=call.provider,
                model=call.model,
                input_tokens=call.input_tokens,
                output_tokens=call.output_tokens,
            )
        )
