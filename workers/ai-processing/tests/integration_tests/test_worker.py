"""The worker with a real broker. Only Platform Core and the model are replaced."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from aio_pika import ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractConnection, AbstractIncomingMessage, AbstractQueue
from contracts.messaging import (
    QuizGenerated,
    QuizRequested,
    ReportTextsCompleted,
    ReportTextsFailed,
    ReportTextsRequested,
)
from src.adapters.broker import connect
from src.adapters.event_publisher import EVENTS_EXCHANGE, EventPublisher
from src.adapters.task_consumer import TaskConsumer
from src.application.errors import WritingError
from src.application.quiz_tasks import WriteQuiz
from src.application.write_report_texts import WriteReportTexts
from src.config import RabbitMQSettings

from tests.fakes import TEXTS, FakeSource, FakeWriter, make_report
from tests.unit_tests.test_quiz_agents import QUIZ
from tests.unit_tests.test_quiz_tasks import CARD, FakeQuizzes

DELAYS = (timedelta(milliseconds=100), timedelta(milliseconds=200))
REPORT = make_report()
BODY = ReportTextsRequested(assessment_id=REPORT.assessment_id).model_dump_json().encode()


class Stand:
    """A running worker and the queue of one consumer of its events."""

    def __init__(self, settings: RabbitMQSettings, channel: AbstractChannel, results: AbstractQueue) -> None:
        self.settings, self.channel, self.results = settings, channel, results
        self.publisher = EventPublisher(settings)
        self.task: asyncio.Task[None] | None = None

    def start(self, writer: FakeWriter) -> None:
        write_texts = WriteReportTexts(FakeSource(REPORT), writer, self.publisher)
        queue = self.settings.report_writer_queue_name
        consumer = TaskConsumer(self.settings, queue, ReportTextsRequested, write_texts, DELAYS)
        self.task = asyncio.create_task(consumer.run())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.publisher.close()

    async def send(self, body: bytes) -> None:
        name = self.settings.report_writer_queue_name
        await self.channel.declare_queue(name, durable=True)
        await self.channel.default_exchange.publish(Message(body), routing_key=name)

    async def result(self) -> AbstractIncomingMessage:
        return await take(self.results)

    async def dead_letter(self) -> AbstractIncomingMessage:
        name = f"{self.settings.report_writer_queue_name}.dlq"
        return await take(await self.channel.declare_queue(name, durable=True))


async def take(queue: AbstractQueue) -> AbstractIncomingMessage:
    async with asyncio.timeout(10):
        while (message := await queue.get(no_ack=True, fail=False)) is None:
            await asyncio.sleep(0.05)
    return message


@pytest_asyncio.fixture
async def stand() -> AsyncIterator[Stand]:
    settings = RabbitMQSettings(report_writer_queue_name=f"test.report-texts.{uuid4()}")
    async with await connect(settings) as connection:
        channel = await connection.channel()
        exchange = await channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
        results = await channel.declare_queue(f"test.report-results.{uuid4()}", exclusive=True)
        await results.bind(exchange, "report_texts.*")
        # The usage needs a queue too, because an event without one is an error.
        usage = await channel.declare_queue(f"test.usage.{uuid4()}", exclusive=True)
        await usage.bind(exchange, "model_usage.recorded")
        stand = Stand(settings, channel, results)
        yield stand
        await stand.stop()
        name = settings.report_writer_queue_name
        for queue in (name, f"{name}.dlq", f"{name}.retry.100ms", f"{name}.retry.200ms"):
            await channel.queue_delete(queue)


async def test_texts_are_an_event_in_the_common_exchange(stand: Stand) -> None:
    stand.start(FakeWriter())
    await stand.send(BODY)

    message = await stand.result()

    event = ReportTextsCompleted.model_validate_json(message.body)
    assert message.routing_key == message.type == "report_texts.completed"
    assert message.message_id == str(event.event_id)
    assert (event.payload.assessment_id, event.payload.texts) == (REPORT.assessment_id, TEXTS)


async def test_temporary_failure_is_repeated_before_one_result(stand: Stand) -> None:
    writer = FakeWriter(*[WritingError("AI_TIMEOUT", retryable=True)] * 2)
    stand.start(writer)
    await stand.send(BODY)

    assert json.loads((await stand.result()).body)["event_type"] == "report_texts.completed"
    assert writer.call_count == 3
    assert await stand.results.get(no_ack=True, fail=False) is None


async def test_last_failure_is_published_and_the_task_goes_to_the_dlq(stand: Stand) -> None:
    stand.start(FakeWriter(*[WritingError("AI_TIMEOUT", retryable=True)] * 3))
    await stand.send(BODY)

    event = ReportTextsFailed.model_validate_json((await stand.result()).body)
    assert event.payload.error_code == "AI_TIMEOUT"
    assert (await stand.dead_letter()).body == BODY


async def test_malformed_task_does_not_stop_the_worker(stand: Stand) -> None:
    stand.start(FakeWriter())
    await stand.send(b"not json")
    await stand.send(BODY)

    assert json.loads((await stand.result()).body)["event_type"] == "report_texts.completed"
    assert (await stand.dead_letter()).body == b"not json"


async def test_quiz_goes_through_the_broker_in_both_directions(stand: Stand) -> None:
    quizzes = FakeQuizzes()
    name = f"test.quizzes.{uuid4()}"
    exchange = await stand.channel.get_exchange(EVENTS_EXCHANGE)
    results = await stand.channel.declare_queue(f"test.quiz-results.{uuid4()}", exclusive=True)
    await results.bind(exchange, "quiz.*")
    consumer = TaskConsumer(stand.settings, name, QuizRequested, WriteQuiz(quizzes, quizzes, stand.publisher), DELAYS)
    stand.task = asyncio.create_task(consumer.run())
    await stand.channel.declare_queue(name, durable=True)
    task = QuizRequested(quiz_id=QUIZ.quiz_id).model_dump_json().encode()
    await stand.channel.default_exchange.publish(Message(task), routing_key=name)

    event = QuizGenerated.model_validate_json((await take(results)).body)

    assert (event.payload.quiz_id, event.payload.questions) == (QUIZ.quiz_id, [CARD])
    await stand.stop()
    for queue in (name, f"{name}.dlq", f"{name}.retry.100ms", f"{name}.retry.200ms"):
        await stand.channel.queue_delete(queue)


async def test_disconnect_cancels_stale_work_and_redelivers(stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.adapters import task_consumer

    connections = []
    started = asyncio.Event()
    cancelled = asyncio.Event()
    attempts = []

    async def tracked_connect(settings: RabbitMQSettings) -> AbstractConnection:
        connection = await connect(settings)
        connections.append(connection)
        return connection

    async def handle(task: ReportTextsRequested, *, is_last_attempt: bool) -> None:
        attempts.append(task.assessment_id)
        if len(attempts) == 1:
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        else:
            await write(task, is_last_attempt=is_last_attempt)

    monkeypatch.setattr(task_consumer, "connect", tracked_connect)
    write = WriteReportTexts(FakeSource(REPORT), FakeWriter(), stand.publisher)
    name = stand.settings.report_writer_queue_name
    consumer = TaskConsumer(stand.settings, name, ReportTextsRequested, handle, DELAYS)
    stand.task = asyncio.create_task(consumer.run())
    await stand.send(BODY)
    async with asyncio.timeout(10):
        await started.wait()
        await connections[0].close()
        await cancelled.wait()
        result = await stand.result()
    assert result.routing_key == "report_texts.completed"
    assert attempts == [REPORT.assessment_id] * 2
    assert len(connections) == 2
