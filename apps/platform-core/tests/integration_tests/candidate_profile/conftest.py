import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import aioboto3
import httpx
import pytest_asyncio
from aio_pika import Message
from aio_pika.abc import AbstractChannel
from pydantic import SecretStr
from shared_models.messaging import CvAnalysisCompleted, CvAnalysisFailed
from shared_models.messaging.cv_events import CvAnalysisFailedPayload
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.candidate_profile.analysis.results import create_results_subscription
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.config import S3Settings, Settings
from platform_core.main import create_app
from platform_core.platform.db.engine import create_session_factory
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.consumer import EventConsumer
from platform_core.platform.messaging.outbox import EVENTS_EXCHANGE
from tests.integration_tests.identity.conftest import Session, running_identity
from tests.integration_tests.workspaces.conftest import Workspaces

PDF = b"%PDF-1.7 test"
TOKEN = "internal-test-token"
SAMPLES = Path(__file__).resolve().parents[5] / "libs/contracts/tests/message_samples"
CONSENT = {"kind": "cv_ai_provider", "document_version": "2026-12-16"}


class Bucket:
    """Direct access to the storage."""

    def __init__(self, settings: S3Settings) -> None:
        self.name = settings.bucket_name
        self._options = {
            "endpoint_url": settings.endpoint_url,
            "aws_access_key_id": settings.access_key,
            "aws_secret_access_key": settings.secret_access_key.get_secret_value(),
            "region_name": settings.region_name,
        }

    def client(self) -> Any:
        return aioboto3.Session().client("s3", **self._options)

    async def keys(self) -> set[str]:
        async with self.client() as s3:
            found = await s3.list_objects_v2(Bucket=self.name)
        return {item["Key"] for item in found.get("Contents", [])}

    async def put(self, key: str) -> None:
        async with self.client() as s3:
            await s3.put_object(Bucket=self.name, Key=key, Body=PDF)


@dataclass
class Cvs(Workspaces):
    """People with CVs. The background tasks run only after ``start``."""

    settings: Settings
    bucket: Bucket
    channel: AbstractChannel
    running: AsyncExitStack[bool | None]

    async def start(self) -> None:
        """Start another instance of the application with its dispatcher, consumers and cleanup."""
        app = create_app(self.settings)
        await self.running.enter_async_context(app.router.lifespan_context(app))

    @asynccontextmanager
    async def another_app(self) -> AsyncIterator[httpx.AsyncClient]:
        """The application with the changed settings."""
        app = create_app(self.settings)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as client:
            yield client
        await app.state.container.close()

    async def consenting(self, username: str) -> Session:
        session = await self.person(username)
        await self.accept(session)
        return session

    async def accept(self, session: Session) -> None:
        response = await session.request("POST", "/user/me/consents", json=CONSENT)
        assert response.status_code == 201, response.text

    async def personal(self, session: Session) -> str:
        [row] = await self.query(
            "SELECT id FROM workspaces WHERE owner_user_id = :id AND kind = 'personal'", id=session.user_id
        )
        return str(row.id)

    async def upload(
        self, workspace_id: str, by: Session, content: bytes = PDF, content_type: str = "application/pdf"
    ) -> httpx.Response:
        files = {"file": ("robin.pdf", content, content_type)}
        return await by.request("POST", f"/workspaces/{workspace_id}/cvs", files=files)

    async def add(self, workspace_id: str, by: Session) -> dict[str, Any]:
        response = await self.upload(workspace_id, by)
        assert response.status_code == 202, response.text
        created: dict[str, Any] = response.json()
        return created

    async def add_old(self, by: Session) -> str:
        """Upload through the old route and return the correlation id."""
        response = await by.request("POST", "/user/me/cv/", files={"file": ("robin.pdf", PDF, "application/pdf")})
        assert response.status_code == 202, response.text
        return str(response.json()["correlation_id"])

    async def old_status(self, by: Session) -> dict[str, Any]:
        response = await by.request("GET", "/user/me/cv/status")
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    async def get(self, workspace_id: str, cv: dict[str, Any], by: Session) -> dict[str, Any]:
        response = await by.request("GET", f"/workspaces/{workspace_id}/cvs/{cv['id']}")
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    async def internal(self, method: str, correlation_id: str, token: str | None = TOKEN) -> httpx.Response:
        headers = {"X-Internal-Service-Token": token} if token is not None else {}
        path = f"/api/internal/cv-analyses/{correlation_id}"
        return await self.identity.client.request(method, path, headers=headers)

    async def query(self, statement: str, **parameters: Any) -> list[Any]:
        return await self.identity.query(statement, **parameters)

    async def tasks(self) -> list[dict[str, Any]]:
        rows = await self.query(
            "SELECT body FROM outbox_messages WHERE routing_key = :queue ORDER BY id",
            queue=self.settings.rabbitmq.cv_analyzer_queue_name,
        )
        return [row.body for row in rows]

    async def add_hiring_upload(self) -> str:
        """A CV that user-management-service knows. The rows it refers to do not matter here."""
        correlation_id = uuid4()
        async with self.identity.engine.begin() as connection:
            await connection.exec_driver_sql("SET LOCAL session_replication_role = replica")
            await connection.exec_driver_sql(
                "INSERT INTO assessment_cv_uploads (id, attempt_id, correlation_id, s3_object_key)"
                f" VALUES ('{uuid4()}', '{uuid4()}', '{correlation_id}', 'assessment-cvs/{correlation_id}.pdf')"
            )
        return str(correlation_id)

    async def send(self, body: bytes) -> None:
        await self._declare_results()
        await self.channel.default_exchange.publish(
            Message(body), routing_key=self.settings.rabbitmq.cv_results_queue_name
        )

    async def publish(self, event: CvAnalysisCompleted | CvAnalysisFailed) -> None:
        """Publish like the worker does."""
        await self._declare_results()
        exchange = await self.channel.get_exchange(EVENTS_EXCHANGE)
        await exchange.publish(Message(event.model_dump_json().encode()), routing_key=event.event_type)

    async def _declare_results(self) -> None:
        """The queue must exist before an event, and the started application creates it only a moment later."""
        subscription = create_results_subscription(self.settings.rabbitmq.cv_results_queue_name)
        await EventConsumer(subscription, BrokerConnection(self.settings.rabbitmq), self.unit_of_work).declare(
            self.channel
        )

    async def wait_for_marker(self) -> None:
        """The queue keeps the order, so when the result of a new CV is there, everything before it is processed."""
        marker = await self.person(f"marker{uuid4().hex[:8]}", phone_number=f"+{uuid4().int % 10**12:012d}")
        await self.publish(completed(await self.add_old(marker)))
        async with asyncio.timeout(20):
            while (await self.old_status(marker))["status"] != "completed":
                await asyncio.sleep(0.05)

    def unit_of_work(self) -> CandidateProfileUnitOfWork:
        return CandidateProfileUnitOfWork(create_session_factory(self.identity.engine))


def completed(correlation_id: str, specialization: str = "Backend Developer") -> CvAnalysisCompleted:
    sample = json.loads((SAMPLES / "CvAnalysisCompleted.v1.json").read_text(encoding="utf-8"))
    sample |= {"event_id": str(uuid4()), "correlation_id": correlation_id}
    sample["payload"]["correlation_id"] = correlation_id
    sample["payload"]["cv"]["specialization"] = specialization
    return CvAnalysisCompleted.model_validate(sample)


def failed(correlation_id: str, error_code: str = "INVALID_PDF") -> CvAnalysisFailed:
    return CvAnalysisFailed(payload=CvAnalysisFailedPayload(correlation_id=UUID(correlation_id), error_code=error_code))


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error_code"]


@pytest_asyncio.fixture
async def cvs(settings: Settings, engine: AsyncEngine) -> AsyncIterator[Cvs]:
    """Every test has its own bucket and queues."""
    suffix = uuid4().hex[:8]
    settings.s3.bucket_name = f"test-{suffix}"
    settings.rabbitmq.cv_analyzer_queue_name = f"test.{suffix}.cv-analyze"
    settings.rabbitmq.cv_results_queue_name = f"test.{suffix}.cv-results"
    settings.internal_service_token = SecretStr(TOKEN)
    bucket = Bucket(settings.s3.model_copy())
    broker = BrokerConnection(settings.rabbitmq.model_copy())
    channel = await (await broker.get()).channel(on_return_raises=True)
    await channel.declare_queue(settings.rabbitmq.cv_analyzer_queue_name, durable=True)
    async with bucket.client() as s3:
        await s3.create_bucket(Bucket=bucket.name)
    async with running_identity(settings, engine) as identity:
        async with AsyncExitStack() as running:
            yield Cvs(identity, settings, bucket, channel, running)
        await identity.query("TRUNCATE cv_file_deletions, legacy_cv_results, assessment_cv_uploads")
    for name in (settings.rabbitmq.cv_analyzer_queue_name, settings.rabbitmq.cv_results_queue_name):
        for ending in ("", ".dlq", ".retry.10000ms", ".retry.60000ms", ".retry.300000ms"):
            await channel.queue_delete(name + ending)
    await broker.close()
    async with bucket.client() as s3:
        for key in await bucket.keys():
            await s3.delete_object(Bucket=bucket.name, Key=key)
        await s3.delete_bucket(Bucket=bucket.name)
