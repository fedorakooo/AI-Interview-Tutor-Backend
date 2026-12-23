from collections.abc import Sequence
from uuid import UUID

from ai_providers import ModelCall
from shared_models.messaging import ModelUsageRecorded, ModelUsageRecordedPayload

from src.application.interfaces import IEventPublisher


async def publish_usage(
    publisher: IEventPublisher,
    calls: Sequence[ModelCall],
    *,
    workspace_id: UUID,
    correlation_id: UUID,
    session_id: UUID | None,
) -> None:
    """Core adds it to the cost of the interview, or of the workspace alone when there is no interview."""
    for call in calls:
        await publisher.publish(
            ModelUsageRecorded(
                correlation_id=correlation_id,
                workspace_id=workspace_id,
                payload=ModelUsageRecordedPayload(
                    session_id=session_id,
                    agent=call.agent,
                    provider=call.provider,
                    model=call.model,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                ),
            )
        )
