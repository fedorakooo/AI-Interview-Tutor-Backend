from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from ai_providers import AiModels
from redis.asyncio import Redis
from src.agents.answer_evaluator.agent import AnswerEvaluator
from src.agents.hint_writer.agent import HintWriter
from src.agents.interviewer.agent import InterviewerAgent
from src.agents.usage.usage_recorder import UsageRecorder
from src.app.storage import Storage
from src.application.interfaces.connection_watch_service import IConnectionWatchService
from src.application.interfaces.data_erasure_service import IDataErasureService
from src.application.interfaces.interview_command_service import IInterviewCommandService
from src.application.interfaces.interview_session_service import IInterviewSessionService
from src.application.interfaces.session_result_service import ISessionResultService
from src.application.services.candidate_turn import CandidateTurn
from src.application.services.connection_watch_service import ConnectionWatchService
from src.application.services.context_loader import ContextLoader
from src.application.services.data_erasure_service import DataErasureService
from src.application.services.event_dispatcher import EventDispatcher
from src.application.services.evidence_recorder import EvidenceRecorder
from src.application.services.inactive_session_closer import InactiveSessionCloser
from src.application.services.interview_command_service import InterviewCommandService
from src.application.services.interview_session_service import InterviewSessionService
from src.application.services.interviewer_turn import InterviewerTurn
from src.application.services.model_usage_writer import ModelUsageWriter
from src.application.services.periodic_task import PeriodicTask
from src.application.services.reply_failure_handler import ReplyFailureHandler
from src.application.services.session_closer import SessionCloser
from src.application.services.session_result_service import SessionResultService
from src.config import settings
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.interfaces.ai.hint_writer import IHintWriter
from src.domain.interfaces.ai.interviewer_agent import IInterviewerAgent
from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.interfaces.messaging.event_publisher import IEventPublisher
from src.domain.interfaces.session.session_lock import ISessionLock
from src.infrastructure.jwt.core_session_token_verifier import CoreSessionTokenVerifier
from src.infrastructure.platform_core.interview_context_client import CoreInterviewContextClient
from src.infrastructure.rabbitmq.event_publisher import EventPublisher
from src.infrastructure.redis.pending_model_usage import RedisPendingModelUsage
from src.infrastructure.redis.session_lock import SessionLock

EVENT_DISPATCH_SECONDS = 1.0
USAGE_RECOVERY_SECONDS = 5.0
INACTIVITY_CHECK_SECONDS = 60.0
OUTBOX_CLEANUP_SECONDS = 3600.0


@dataclass
class AppContainer:
    interview_session_service: IInterviewSessionService
    interview_command_service: IInterviewCommandService
    connection_watch_service: IConnectionWatchService
    data_erasure_service: IDataErasureService
    session_result_service: ISessionResultService
    event_publisher: IEventPublisher
    usage_writer: ModelUsageWriter
    periodic_tasks: Sequence[PeriodicTask]


def build_container(
    storage: Storage,
    redis_client: Redis,
    http_client: httpx.AsyncClient,
    *,
    lock: ISessionLock | None = None,
    evaluator: IAnswerEvaluator | None = None,
    interviewer: IInterviewerAgent | None = None,
    hint_writer: IHintWriter | None = None,
    event_publisher: IEventPublisher | None = None,
    context_client: IInterviewContextClient | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AppContainer:
    usage_writer = ModelUsageWriter(storage.event_outbox, RedisPendingModelUsage(redis_client))
    usage_recorder = UsageRecorder(usage_writer, clock)

    def ai_models(specs: str) -> AiModels:
        return AiModels(specs, settings.ai_provider_settings, usage_recorder)

    lock = lock or SessionLock(redis_client)
    evaluator = evaluator or AnswerEvaluator(ai_models(settings.interview_evaluator_models))
    interviewer = interviewer or InterviewerAgent(ai_models(settings.interview_interviewer_models))
    hint_writer = hint_writer or HintWriter(ai_models(settings.interview_hint_models))
    event_publisher = event_publisher or EventPublisher(settings.rabbitmq_settings.url)
    platform_core = settings.platform_core_settings
    context_client = context_client or CoreInterviewContextClient(
        client=http_client, base_url=platform_core.url, service_token=platform_core.internal_service_token
    )
    context_loader = ContextLoader(CoreSessionTokenVerifier(settings.jwt_settings.public_key), context_client)

    session_closer = SessionCloser(storage.events, clock)
    evidence_recorder = EvidenceRecorder(storage.events, evaluator, clock)
    reply_failure_handler = ReplyFailureHandler(storage.events, storage.activity, clock)
    interviewer_turn = InterviewerTurn(storage.events, interviewer, session_closer, reply_failure_handler, clock)
    candidate_turn = CandidateTurn(lock, storage.events, evidence_recorder, interviewer_turn, clock)
    event_dispatcher = EventDispatcher(storage.event_outbox, event_publisher, clock)
    inactive_session_closer = InactiveSessionCloser(storage.events, storage.activity, clock)

    return AppContainer(
        interview_session_service=InterviewSessionService(
            context_loader,
            lock,
            storage.events,
            evidence_recorder,
            interviewer_turn,
            candidate_turn,
            clock,
        ),
        interview_command_service=InterviewCommandService(
            lock, storage.events, candidate_turn, evidence_recorder, session_closer, hint_writer, clock
        ),
        connection_watch_service=ConnectionWatchService(storage.events, settings.interview_connection_check_seconds),
        data_erasure_service=DataErasureService(lock, storage.session_data),
        session_result_service=SessionResultService(storage.events),
        event_publisher=event_publisher,
        usage_writer=usage_writer,
        periodic_tasks=(
            PeriodicTask("recovering model usage", usage_writer.recover, USAGE_RECOVERY_SECONDS),
            PeriodicTask("publishing events", event_dispatcher.dispatch_once, EVENT_DISPATCH_SECONDS),
            PeriodicTask("deleting old messages", event_dispatcher.delete_old, OUTBOX_CLEANUP_SECONDS),
            PeriodicTask("closing inactive sessions", inactive_session_closer.close_once, INACTIVITY_CHECK_SECONDS),
        ),
    )
