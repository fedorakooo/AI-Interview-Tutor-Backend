from collections.abc import Sequence

from pydantic import TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.interfaces.repositories.pending_model_usage import IPendingModelUsage

KEY = "interview:pending-model-usage"
USAGE = TypeAdapter(ModelUsageRecorded)


class RedisPendingModelUsage(IPendingModelUsage):
    def __init__(self, client: Redis) -> None:
        self._client = client

    async def save(self, events: Sequence[ModelUsageRecorded]) -> None:
        try:
            await self._client.hset(KEY, mapping={str(event.event_id): USAGE.dump_json(event) for event in events})
        except RedisError:
            raise DependencyUnavailableError() from None

    async def read(self, limit: int) -> list[ModelUsageRecorded]:
        events: list[ModelUsageRecorded] = []
        try:
            async for field, body in self._client.hscan_iter(KEY, count=limit):
                event = USAGE.validate_json(body)
                if field not in (str(event.event_id), str(event.event_id).encode()):
                    raise DependencyUnavailableError()
                events.append(event)
                if len(events) == limit:
                    break
        except (RedisError, ValidationError):
            raise DependencyUnavailableError() from None
        return events

    async def remove(self, events: Sequence[ModelUsageRecorded]) -> None:
        try:
            await self._client.hdel(KEY, *(str(event.event_id) for event in events))
        except RedisError:
            raise DependencyUnavailableError() from None
