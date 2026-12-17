import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from redis.asyncio import Redis
from src.app.storage import Storage, postgres_storage
from src.application.dtos.message_completed import MessageCompleted
from src.config import PostgresSettings
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.events.evidence_recorded import EvidenceRecorded
from src.domain.events.focus_coverage_changed import FocusCoverageChanged
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.exceptions.session_errors import SessionBusyError, SessionErasedError, SessionReplacedError
from src.domain.value_objects.interview_context import InterviewContext
from src.infrastructure.postgres.engine import create_engine
from src.infrastructure.redis.client import create_redis_client
from src.infrastructure.redis.session_lock import SessionLock

from tests.fakes.ai import ScriptedEvaluator
from tests.fakes.builders import build_context
from tests.fakes.stack import FakeStack
from tests.integration_tests.conftest import COMPLETED_QUEUE

TIMEOUT_SECONDS = 10


class Instance:
    """One process of the service with its own connections, scripted models and the shared PostgreSQL and Redis."""

    def __init__(self, context: InterviewContext, storage: Storage, redis: Redis) -> None:
        self.storage = storage
        self.evaluator = ScriptedEvaluator()
        self.stack = FakeStack(context=context, evaluator=self.evaluator, storage=storage, lock=SessionLock(redis))
        self.service = self.stack.container.interview_session_service
        self.watch = self.stack.container.connection_watch_service
        self.interviewer = self.stack.interviewer
        self.connection = InterviewConnection(session_id=context.session_id, context=context)

    async def connect(self) -> None:
        self.connection = await self.service.register_connection(self.connection)

    async def open(self) -> list:
        return [output async for output in self.service.open_session(self.connection, None)]

    async def answer(self, text: str, turn_id: UUID) -> list:
        return [output async for output in self.service.answer(self.connection, turn_id, text)]


@pytest_asyncio.fixture
async def redis() -> AsyncIterator[Redis]:
    create_redis_client.cache_clear()
    client = create_redis_client()
    yield client
    await client.aclose()
    create_redis_client.cache_clear()


@pytest_asyncio.fixture
async def instances(postgres: Storage, redis: Redis) -> AsyncIterator[tuple[Instance, Instance]]:
    context = build_context()
    second_storage = postgres_storage(create_engine(PostgresSettings()), COMPLETED_QUEUE)
    await redis.delete(lock_key(context))
    yield Instance(context, postgres, redis), Instance(context, second_storage, redis)
    await redis.delete(lock_key(context))
    await second_storage.close()


def lock_key(context: InterviewContext) -> str:
    return f"interview:lock:{context.session_id}"


async def start_reply(instance: Instance, turn_id: UUID) -> asyncio.Task:
    await instance.connect()
    await instance.open()
    instance.interviewer.gate = asyncio.Event()
    turn = asyncio.create_task(instance.answer("I would run EXPLAIN first", turn_id))
    async with asyncio.timeout(TIMEOUT_SECONDS):
        while not instance.interviewer.open_streams:
            await asyncio.sleep(0.01)
    return turn


async def assert_one_turn(instance: Instance, turn_id: UUID) -> None:
    events = await instance.storage.events.list_events(instance.connection.session_id)
    kinds = [type(event) for event in events]
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    assert (kinds.count(EvidenceRecorded), kinds.count(FocusCoverageChanged)) == (1, 1)
    assert [event.turn_id for event in events if isinstance(event, InterviewerMessage)].count(turn_id) == 1


async def test_new_connection_on_another_instance_continues_the_turn(instances: tuple[Instance, Instance]) -> None:
    first, second = instances
    turn_id = uuid4()
    turn = await start_reply(first, turn_id)

    await second.connect()
    with pytest.raises(SessionReplacedError):
        await asyncio.wait_for(first.watch.wait_until_refused(first.connection), TIMEOUT_SECONDS)
    # The endpoint cancels the turn of a replaced connection, and that frees the lock.
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    reply = (await second.open())[-1]

    assert isinstance(reply, MessageCompleted) and reply.turn_id == turn_id
    assert second.evaluator.requests == []
    await assert_one_turn(second, turn_id)


@pytest.mark.parametrize("is_second_first", [True, False])
async def test_late_reply_of_the_old_instance_is_refused_even_without_the_lock(
    instances: tuple[Instance, Instance], redis: Redis, is_second_first: bool
) -> None:
    first, second = instances
    turn_id = uuid4()
    turn = await start_reply(first, turn_id)
    await second.connect()
    # As after a restart of Redis: both instances now work on the same turn.
    await redis.delete(lock_key(first.stack.context))

    if is_second_first:
        await second.open()
    assert first.interviewer.gate is not None
    first.interviewer.gate.set()
    with pytest.raises(SessionReplacedError):
        await turn
    if not is_second_first:
        await second.open()

    await assert_one_turn(second, turn_id)


async def test_lock_is_kept_longer_than_its_time_to_live(redis: Redis) -> None:
    session_id = uuid4()
    short = SessionLock(redis, ttl_seconds=0.3, wait_seconds=0)

    async with short.hold(session_id):
        await asyncio.sleep(0.9)
        with pytest.raises(SessionBusyError):
            async with short.hold(session_id):
                pass

    assert await redis.exists(f"interview:lock:{session_id}") == 0


async def test_replaced_connection_cannot_replay_a_stored_reply(instances: tuple[Instance, Instance]) -> None:
    first, second = instances
    turn_id = uuid4()
    answer = "I would run EXPLAIN first"
    await first.connect()
    await first.open()
    reply = await first.answer(answer, turn_id)
    await second.connect()

    with pytest.raises(SessionReplacedError):
        await first.answer(answer, turn_id)
    with pytest.raises(SessionReplacedError):
        await first.service.transcript(first.connection, None)
    assert await second.answer(answer, turn_id) == [reply[-1]]


async def test_erasure_on_one_instance_refuses_the_late_write_of_another(
    instances: tuple[Instance, Instance], redis: Redis, postgres: Storage
) -> None:
    first, second = instances
    turn = await start_reply(first, uuid4())
    session_id = first.connection.session_id
    with pytest.raises(SessionBusyError):
        await second.stack.container.data_erasure_service.erase(session_id)

    await redis.delete(lock_key(first.stack.context))
    await second.stack.container.data_erasure_service.erase(session_id)
    assert first.interviewer.gate is not None
    first.interviewer.gate.set()

    with pytest.raises(SessionErasedError):
        await turn
    with pytest.raises(SessionErasedError):
        await second.connect()
    assert await postgres.events.list_events(session_id) == []
