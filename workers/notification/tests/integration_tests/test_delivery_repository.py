import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import asyncpg
import pytest
from src.adapters.delivery_repository import PostgresDeliveryRepository
from src.domain.errors import DeliveryInProgressError


async def stored(pool: asyncpg.Pool, message_id: UUID) -> tuple[str, int, str | None, bool]:
    row = await pool.fetchrow(
        "SELECT status, attempts, error_code, sent_at IS NOT NULL FROM notification.deliveries WHERE message_id = $1",
        message_id,
    )
    return tuple(row)


async def test_sent_delivery_never_starts_again(pool: asyncpg.Pool) -> None:
    deliveries, message_id = PostgresDeliveryRepository(pool, timedelta(0)), uuid4()
    assert await deliveries.start(message_id, "password_reset") == 1
    await deliveries.record_sent(message_id)
    assert await deliveries.start(message_id, "password_reset") is None
    assert await stored(pool, message_id) == ("sent", 1, None, True)


@pytest.mark.parametrize(("will_retry", "status"), [(True, "retrying"), (False, "failed")])
async def test_failed_attempt_can_be_repeated(pool: asyncpg.Pool, will_retry: bool, status: str) -> None:
    deliveries, message_id = PostgresDeliveryRepository(pool), uuid4()
    await deliveries.start(message_id, "password_reset")
    await deliveries.record_failure(message_id, 1, "Throttling", will_retry=will_retry)
    assert await stored(pool, message_id) == (status, 1, "Throttling", False)
    assert await deliveries.start(message_id, "password_reset") == 2
    assert await stored(pool, message_id) == ("sending", 2, None, False)


async def test_only_one_of_parallel_workers_gets_the_delivery(pool: asyncpg.Pool) -> None:
    deliveries, message_id = PostgresDeliveryRepository(pool), uuid4()
    results = await asyncio.gather(
        *(deliveries.start(message_id, "password_reset") for _ in range(10)), return_exceptions=True
    )
    assert [item for item in results if not isinstance(item, DeliveryInProgressError)] == [1]


async def test_delivery_of_a_stopped_worker_is_taken_over(pool: asyncpg.Pool) -> None:
    deliveries, message_id = PostgresDeliveryRepository(pool), uuid4()
    await deliveries.start(message_id, "password_reset")
    await pool.execute("UPDATE notification.deliveries SET updated_at = now() - interval '59 seconds'")
    with pytest.raises(DeliveryInProgressError):
        await deliveries.start(message_id, "password_reset")
    await pool.execute("UPDATE notification.deliveries SET updated_at = now() - interval '61 seconds'")
    assert await deliveries.start(message_id, "password_reset") == 2

    # The first worker was only slow. Its failure must not touch the new attempt, but its success is a fact.
    await deliveries.record_failure(message_id, 1, "ReadTimeoutError", will_retry=True)
    assert await stored(pool, message_id) == ("sending", 2, None, False)
    await deliveries.record_sent(message_id)
    await deliveries.record_failure(message_id, 2, "Throttling", will_retry=True)
    assert await stored(pool, message_id) == ("sent", 2, None, True)
