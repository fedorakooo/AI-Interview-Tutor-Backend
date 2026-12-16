from datetime import timedelta
from uuid import UUID

import asyncpg

from src.domain.entities import DeliveryStatus
from src.domain.errors import DeliveryInProgressError
from src.domain.interfaces import IDeliveryRepository

# Longer than one call of the provider can take. After it, the attempt belongs to a worker that stopped.
RESERVATION = timedelta(minutes=1)

# One statement, so two workers can never reserve the same delivery. A failed delivery can start again, because an
# operator can return its message from the dead-letter queue.
START = """
INSERT INTO notification.deliveries AS stored (message_id, template, status, attempts)
VALUES ($1, $2, 'sending', 1)
ON CONFLICT (message_id) DO UPDATE
SET status = 'sending', attempts = stored.attempts + 1, error_code = NULL, updated_at = now()
WHERE stored.status IN ('retrying', 'failed')
   OR (stored.status = 'sending' AND stored.updated_at < now() - $3::interval)
RETURNING attempts
"""

RECORD_SENT = """
UPDATE notification.deliveries
SET status = 'sent', error_code = NULL, updated_at = now(), sent_at = now()
WHERE message_id = $1
"""

RECORD_FAILURE = """
UPDATE notification.deliveries
SET status = $3, error_code = $4, updated_at = now()
WHERE message_id = $1 AND attempts = $2 AND status = 'sending'
"""


class PostgresDeliveryRepository(IDeliveryRepository):
    def __init__(self, pool: asyncpg.Pool, reservation: timedelta = RESERVATION) -> None:
        self._pool = pool
        self._reservation = reservation

    async def start(self, message_id: UUID, template: str) -> int | None:
        attempt = await self._pool.fetchval(START, message_id, str(template), self._reservation)
        if attempt is not None:
            return attempt
        status = await self._pool.fetchval(
            "SELECT status FROM notification.deliveries WHERE message_id = $1", message_id
        )
        if status == DeliveryStatus.SENT:
            return None
        raise DeliveryInProgressError()

    async def record_sent(self, message_id: UUID) -> None:
        await self._pool.execute(RECORD_SENT, message_id)

    async def record_failure(self, message_id: UUID, attempt: int, error_code: str, *, will_retry: bool) -> None:
        status = DeliveryStatus.RETRYING if will_retry else DeliveryStatus.FAILED
        await self._pool.execute(RECORD_FAILURE, message_id, attempt, status.value, error_code)
