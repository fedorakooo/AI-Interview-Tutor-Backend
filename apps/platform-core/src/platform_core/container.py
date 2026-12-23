from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import APIRouter
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.assessment.module import AssessmentModule, build_assessment
from platform_core.assessment.public import IPersonalWords
from platform_core.billing.module import BillingModule, build_billing
from platform_core.billing.public import IInterviewUsage
from platform_core.candidate_profile.module import CandidateProfileModule, build_candidate_profile
from platform_core.config import Settings
from platform_core.identity.module import IdentityModule, build_identity
from platform_core.identity.public import IAccountDeletionStep
from platform_core.learning.module import LearningModule, build_learning
from platform_core.notifications.module import NotificationsModule, build_notifications
from platform_core.notifications.public import IWorkspaceEmails
from platform_core.platform.background import BackgroundTask
from platform_core.platform.db.engine import create_engine, create_session_factory
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.extensions import (
    Extension,
    ExtensionContext,
    Registration,
    check_queues,
    check_steps,
    merge_dependencies,
)
from platform_core.platform.http.health import ReadinessCheck
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.cleanup import OutboxCleanup
from platform_core.platform.messaging.consumer import EventConsumer, Subscription
from platform_core.platform.messaging.dispatcher import OutboxDispatcher
from platform_core.text_tasks.interfaces import NoTextTasks
from platform_core.text_tasks.public import ITextTasks, ITextTaskSource
from platform_core.text_tasks.requests import TextTasks
from platform_core.text_tasks.routes import create_internal_text_tasks_router
from platform_core.training.module import TrainingModule, build_training
from platform_core.training.public import IInterviewSessions
from platform_core.workspaces.module import WorkspacesModule, build_workspaces
from platform_core.workspaces.public import IWorkspaceStep


@dataclass(frozen=True)
class Container:
    """Dependencies of one process, wired by hand. Nothing connects before the first use."""

    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    broker: BrokerConnection
    interview_runtime: httpx.AsyncClient
    identity: IdentityModule
    workspaces: WorkspacesModule
    billing: BillingModule
    candidate_profile: CandidateProfileModule
    notifications: NotificationsModule
    training: TrainingModule
    assessment: AssessmentModule
    learning: LearningModule
    subscriptions: Sequence[Subscription]
    registrations: Sequence[Registration] = ()
    extension_dependencies: Mapping[type[Any], object] = field(default_factory=dict)

    def dependency[T](self, interface: type[T], default: T) -> T:
        """Return the implementation that an extension registered, or the one of Core."""
        implementation = self.extension_dependencies.get(interface, default)
        assert isinstance(implementation, interface)
        return implementation

    def text_tasks_router(self) -> APIRouter:
        source = self.dependency(ITextTaskSource, NoTextTasks())  # type: ignore[type-abstract]
        return create_internal_text_tasks_router(source, InternalServiceGuard(self.settings.internal_service_token))

    def unit_of_work(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self.session_factory)

    def readiness_checks(self) -> dict[str, ReadinessCheck]:
        return {"postgres": self._check_postgres, "redis": self._check_redis, "rabbitmq": self.broker.check}

    def background_tasks(self) -> list[BackgroundTask]:
        consumers = [EventConsumer(item, self.broker, self.unit_of_work) for item in self.subscriptions]
        dispatcher = OutboxDispatcher(self.session_factory, self.broker, consumers)
        cleanup = OutboxCleanup(self.session_factory)
        return [
            *(BackgroundTask(f"consumer {item.queue_name}", item.consume, interval_seconds=1) for item in consumers),
            BackgroundTask("outbox dispatcher", dispatcher.dispatch, interval_seconds=1),
            BackgroundTask("outbox cleanup", cleanup.delete_old, interval_seconds=3600),
            BackgroundTask("outbox secrets", cleanup.delete_expired_secrets, interval_seconds=60),
            *self.billing.background_tasks,
            *self.candidate_profile.background_tasks,
            *self.training.background_tasks,
            *self.assessment.background_tasks,
            *self.learning.background_tasks,
            *(task for added in self.registrations for task in added.background_tasks),
        ]

    async def close(self) -> None:
        await self.broker.close()
        await self.interview_runtime.aclose()
        await self.redis.aclose()
        await self.engine.dispose()

    async def _check_postgres(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def _check_redis(self) -> None:
        await self.redis.ping()


def build_container(
    settings: Settings,
    subscriptions: Sequence[Subscription] = (),
    extensions: Sequence[Extension] = (),
) -> Container:
    engine = create_engine(settings.postgres)
    session_factory = create_session_factory(engine)
    candidate_profile = build_candidate_profile(settings, session_factory)
    notifications = build_notifications(settings, session_factory)
    billing = build_billing(settings.billing, session_factory, notifications.plan_notifier)
    training = build_training(settings, session_factory, billing.interview_usage)
    interview_runtime = httpx.AsyncClient(
        base_url=settings.interview_runtime.url,
        headers={"X-Internal-Service-Token": settings.internal_service_token.get_secret_value()},
        timeout=settings.interview_runtime.timeout_seconds,
    )
    assessment = build_assessment(settings, session_factory, interview_runtime, notifications.report_notifier)
    learning = build_learning(settings, session_factory, billing.interview_usage)
    context = ExtensionContext(
        unit_of_work=lambda: SqlAlchemyUnitOfWork(session_factory),
        services={
            IInterviewSessions: training.sessions,
            IInterviewUsage: billing.interview_usage,
            IWorkspaceEmails: notifications.workspace_emails,
            IPersonalWords: assessment.personal_words,
            ITextTasks: TextTasks(settings.rabbitmq.text_writer_queue_name),
        },
    )
    registrations = [item.register(context) for item in extensions]
    steps = [step for added in registrations for step in added.steps]
    check_steps(steps, (IWorkspaceStep, IAccountDeletionStep))
    subscriptions = [
        candidate_profile.subscription,
        notifications.subscription,
        training.subscription,
        *assessment.subscriptions,
        learning.subscription,
        *subscriptions,
        *(item for added in registrations for item in added.subscriptions),
    ]
    check_queues(subscriptions)
    redis = Redis(
        host=settings.redis.host,
        port=settings.redis.port,
        username=settings.redis.user,
        password=settings.redis.password.get_secret_value(),
        decode_responses=True,
    )
    workspaces = build_workspaces(
        session_factory,
        notifications.invitation_sender,
        [
            billing.workspace_step,
            candidate_profile.workspace_step,
            *(step for step in steps if isinstance(step, IWorkspaceStep)),
        ],
    )
    return Container(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        redis=redis,
        broker=BrokerConnection(settings.rabbitmq),
        interview_runtime=interview_runtime,
        identity=build_identity(
            settings,
            session_factory,
            redis,
            [workspaces.registration_step],
            [
                candidate_profile.deletion_step,
                workspaces.deletion_step,
                training.deletion_step,
                assessment.deletion_step,
                *(step for step in steps if isinstance(step, IAccountDeletionStep)),
            ],
        ),
        workspaces=workspaces,
        billing=billing,
        candidate_profile=candidate_profile,
        notifications=notifications,
        training=training,
        assessment=assessment,
        learning=learning,
        subscriptions=subscriptions,
        registrations=registrations,
        extension_dependencies=merge_dependencies(registrations),
    )
