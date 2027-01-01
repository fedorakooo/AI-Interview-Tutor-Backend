from collections.abc import Iterable
from datetime import datetime
from uuid import UUID, uuid4

from ai_providers import ModelCall

from platform_core.billing.application.interfaces import IInterviewUsage
from platform_core.billing.domain.credits import ModelUsage
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


async def record_model_calls(
    calls: Iterable[ModelCall],
    workspace_id: UUID,
    usage: IInterviewUsage,
    uow: SqlAlchemyUnitOfWork,
    *,
    occurred_at: datetime,
) -> None:
    """Store the cost of the calls that Core made itself, outside an interview."""
    for call in calls:
        model_usage = ModelUsage(
            usage_id=uuid4(),
            workspace_id=workspace_id,
            provider=call.provider,
            model=call.model,
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
            occurred_at=occurred_at,
        )
        await usage.record_model_usage(model_usage, uow)
