"""The worker with a real broker and a real object storage. Only Docling and the model are replaced."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import aioboto3
import pytest
import pytest_asyncio
from aio_pika import ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue
from shared_models.messaging import CvAnalysisCompleted, CvAnalysisFailed, CVAnalysisJobMessage
from src.adapters.broker import connect
from src.adapters.file_storage import S3FileStorage
from src.adapters.job_consumer import JobConsumer
from src.adapters.result_publisher import EVENTS_EXCHANGE, EventPublisher
from src.application.analyze_cv import AnalyzeCV
from src.config import RabbitMQSettings, S3Settings
from src.domain.errors import FileMissingError, TransientAnalysisError

from tests.fakes import CV, PDF, FakeAnalyzer, FakeReader

DELAYS = (timedelta(milliseconds=100), timedelta(milliseconds=200))


class Stand:
    """A running worker, the queue of one consumer of its events, and the file of the job."""

    def __init__(self, settings: RabbitMQSettings, storage: S3Settings, channel: AbstractChannel) -> None:
        self.settings, self.storage, self.channel = settings, storage, channel
        self.publisher = EventPublisher(settings)
        self.results: AbstractQueue | None = None
        self.task: asyncio.Task[None] | None = None

    def start(self, analyzer: FakeAnalyzer) -> None:
        analyze_cv = AnalyzeCV(
            S3FileStorage(self.storage), FakeReader(), analyzer, self.publisher, self.storage.cv_max_upload_bytes
        )
        self.task = asyncio.create_task(JobConsumer(self.settings, analyze_cv, DELAYS).run())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.publisher.close()

    async def subscribe(self) -> None:
        exchange = await self.channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
        self.results = await self.channel.declare_queue(f"test.cv-results.{uuid4()}", exclusive=True)
        await self.results.bind(exchange, "cv_analysis.*")

    async def send(self, body: bytes) -> None:
        await self.channel.declare_queue(self.settings.cv_analyzer_queue_name, durable=True)
        await self.channel.default_exchange.publish(Message(body), routing_key=self.settings.cv_analyzer_queue_name)

    async def result(self) -> AbstractIncomingMessage:
        assert self.results is not None
        return await take(self.results)

    async def dead_letter(self) -> AbstractIncomingMessage:
        return await take(await self.channel.declare_queue(f"{self.settings.cv_analyzer_queue_name}.dlq", durable=True))


async def take(queue: AbstractQueue) -> AbstractIncomingMessage:
    async with asyncio.timeout(10):
        while (message := await queue.get(no_ack=True, fail=False)) is None:
            await asyncio.sleep(0.05)
    return message


@pytest_asyncio.fixture
async def stand(job: CVAnalysisJobMessage) -> AsyncIterator[Stand]:
    settings = RabbitMQSettings(cv_analyzer_queue_name=f"test.cv-analyze.{uuid4()}")
    storage = S3Settings(bucket_name=f"test-{uuid4()}")
    client = aioboto3.Session().client(
        "s3",
        endpoint_url=storage.endpoint_url,
        aws_access_key_id=storage.access_key,
        aws_secret_access_key=storage.secret_access_key.get_secret_value(),
        region_name=storage.region_name,
    )
    async with client as s3, await connect(settings) as connection:
        await s3.create_bucket(Bucket=storage.bucket_name)
        await s3.put_object(Bucket=storage.bucket_name, Key=job.s3_object_key, Body=PDF)
        channel = await connection.channel()
        stand = Stand(settings, storage, channel)
        yield stand
        await stand.stop()
        name = settings.cv_analyzer_queue_name
        for queue in (name, f"{name}.dlq", f"{name}.retry.100ms", f"{name}.retry.200ms"):
            await channel.queue_delete(queue)
        await s3.delete_object(Bucket=storage.bucket_name, Key=job.s3_object_key)
        await s3.delete_bucket(Bucket=storage.bucket_name)


async def test_the_result_is_an_event_in_the_common_exchange(stand: Stand, job: CVAnalysisJobMessage) -> None:
    await stand.subscribe()
    stand.start(FakeAnalyzer())
    await stand.send(job.model_dump_json().encode())

    message = await stand.result()

    event = CvAnalysisCompleted.model_validate_json(message.body)
    assert message.routing_key == message.type == "cv_analysis.completed"
    assert message.message_id == str(event.event_id)
    assert (event.payload.correlation_id, event.payload.cv) == (job.correlation_id, CV)


async def test_a_temporary_failure_is_repeated_before_one_result(stand: Stand, job: CVAnalysisJobMessage) -> None:
    await stand.subscribe()
    analyzer = FakeAnalyzer(TransientAnalysisError("down"), TransientAnalysisError("down"))
    stand.start(analyzer)
    await stand.send(job.model_dump_json().encode())

    assert json.loads((await stand.result()).body)["event_type"] == "cv_analysis.completed"
    assert len(analyzer.calls) == 3
    assert stand.results is not None and await stand.results.get(no_ack=True, fail=False) is None


async def test_the_last_failure_is_published_and_the_job_goes_to_the_dlq(
    stand: Stand, job: CVAnalysisJobMessage
) -> None:
    await stand.subscribe()
    stand.start(FakeAnalyzer(*[TransientAnalysisError("down")] * 3))
    await stand.send(job.model_dump_json().encode())

    event = CvAnalysisFailed.model_validate_json((await stand.result()).body)
    assert event.payload.error_code == "TRANSIENT_ERROR"
    assert (await stand.dead_letter()).body == job.model_dump_json().encode()


async def test_a_malformed_job_does_not_stop_the_worker(stand: Stand, job: CVAnalysisJobMessage) -> None:
    await stand.subscribe()
    stand.start(FakeAnalyzer())
    await stand.send(b"not json")
    await stand.send(job.model_dump_json().encode())

    assert json.loads((await stand.result()).body)["event_type"] == "cv_analysis.completed"
    assert (await stand.dead_letter()).body == b"not json"


async def test_a_result_without_any_subscriber_is_not_lost(stand: Stand, job: CVAnalysisJobMessage) -> None:
    """The exchange drops an event without a queue, so the job is repeated until the consumers have started."""
    analyzer = FakeAnalyzer()
    stand.start(analyzer)
    await stand.send(job.model_dump_json().encode())
    async with asyncio.timeout(10):
        # The second call proves that the first result was refused.
        while len(analyzer.calls) < 2:
            await asyncio.sleep(0.01)
    await stand.subscribe()

    assert json.loads((await stand.result()).body)["event_type"] == "cv_analysis.completed"


async def test_a_missing_file_is_distinguished_from_a_storage_failure(stand: Stand) -> None:
    with pytest.raises(FileMissingError):
        await S3FileStorage(stand.storage).read("cvs/unknown.pdf")
