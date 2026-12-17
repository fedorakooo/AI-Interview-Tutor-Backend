from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from ai_providers import AiModels
from jwt_handler.handlers import CandidateInterviewTokenVerifier
from redis.asyncio import Redis
from src.agents.answer_evaluator.agent import AnswerEvaluator
from src.agents.assessment_writer.agent import AssessmentTextWriter
from src.agents.feedback_writer.agent import FeedbackWriter
from src.agents.interviewer.agent import InterviewerAgent
from src.agents.spec_drafter.agent import SpecDrafter
from src.app.storage import Storage
from src.application.interfaces.assessment_report_service import IAssessmentReportService
from src.application.interfaces.candidate_feedback_service import ICandidateFeedbackService
from src.application.interfaces.connection_watch_service import IConnectionWatchService
from src.application.interfaces.data_erasure_service import IDataErasureService
from src.application.interfaces.interview_session_service import IInterviewSessionService
from src.application.interfaces.template_draft_service import ITemplateDraftService
from src.application.services.assessment_report_service import AssessmentReportService
from src.application.services.candidate_feedback_service import CandidateFeedbackService
from src.application.services.completion_outbox_dispatcher import CompletionOutboxDispatcher
from src.application.services.completion_publisher import CompletionPublisher
from src.application.services.connection_watch_service import ConnectionWatchService
from src.application.services.context_loader import ContextLoader, ContextSource
from src.application.services.cv_loader import CvLoader
from src.application.services.data_erasure_service import DataErasureService
from src.application.services.evidence_recorder import EvidenceRecorder
from src.application.services.interview_session_service import InterviewSessionService
from src.application.services.interviewer_turn import InterviewerTurn
from src.application.services.report_loader import ReportLoader
from src.application.services.template_draft_service import TemplateDraftService
from src.config import settings
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.interfaces.ai.assessment_text_writer import IAssessmentTextWriter
from src.domain.interfaces.ai.feedback_writer import IFeedbackWriter
from src.domain.interfaces.ai.interviewer_agent import IInterviewerAgent
from src.domain.interfaces.ai.spec_drafter import ISpecDrafter
from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.interfaces.messaging.assessment_completed_publisher import IAssessmentCompletedPublisher
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.interfaces.session.session_lock import ISessionLock
from src.infrastructure.jwt.core_session_token_verifier import CoreSessionTokenVerifier
from src.infrastructure.jwt.legacy_attempt_token_verifier import LegacyAttemptTokenVerifier
from src.infrastructure.platform_core.candidate_cv_client import CandidateCvClient
from src.infrastructure.platform_core.interview_context_client import CoreInterviewContextClient
from src.infrastructure.rabbitmq.assessment_completed_publisher import AssessmentCompletedPublisher
from src.infrastructure.redis.session_lock import SessionLock
from src.infrastructure.user_management.legacy_assessment_context_client import LegacyAssessmentContextClient


@dataclass
class AppContainer:
    interview_session_service: IInterviewSessionService
    connection_watch_service: IConnectionWatchService
    assessment_report_service: IAssessmentReportService
    candidate_feedback_service: ICandidateFeedbackService
    template_draft_service: ITemplateDraftService
    data_erasure_service: IDataErasureService
    completion_dispatcher: CompletionOutboxDispatcher
    completed_publisher: IAssessmentCompletedPublisher


def build_container(
    storage: Storage,
    redis_client: Redis,
    http_client: httpx.AsyncClient,
    *,
    cv_repository: ICandidateCvRepository | None = None,
    lock: ISessionLock | None = None,
    evaluator: IAnswerEvaluator | None = None,
    interviewer: IInterviewerAgent | None = None,
    assessment_text_writer: IAssessmentTextWriter | None = None,
    feedback_writer: IFeedbackWriter | None = None,
    spec_drafter: ISpecDrafter | None = None,
    completed_publisher: IAssessmentCompletedPublisher | None = None,
    core_context_client: IInterviewContextClient | None = None,
    legacy_context_client: IInterviewContextClient | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AppContainer:
    def ai_models(specs: str) -> AiModels:
        return AiModels(specs, settings.ai_provider_settings)

    platform_core = settings.platform_core_settings
    cv_repository = cv_repository or CandidateCvClient(
        client=http_client, base_url=platform_core.url, service_token=platform_core.internal_service_token
    )
    lock = lock or SessionLock(redis_client)
    evaluator = evaluator or AnswerEvaluator(ai_models(settings.interview_evaluator_models))
    interviewer = interviewer or InterviewerAgent(ai_models(settings.interview_interviewer_models))
    assessment_text_writer = assessment_text_writer or AssessmentTextWriter(ai_models(settings.interview_report_models))
    feedback_writer = feedback_writer or FeedbackWriter(ai_models(settings.interview_feedback_models))
    spec_drafter = spec_drafter or SpecDrafter(ai_models(settings.interview_spec_models))
    completed_publisher = completed_publisher or AssessmentCompletedPublisher(
        amqp_url=settings.rabbitmq_settings.url,
        queue_name=settings.rabbitmq_settings.assessment_completed_queue_name,
    )
    user_management = settings.user_management_settings
    core_context_client = core_context_client or CoreInterviewContextClient(
        client=http_client, base_url=platform_core.url, service_token=platform_core.internal_service_token
    )
    legacy_context_client = legacy_context_client or LegacyAssessmentContextClient(
        client=http_client,
        base_url=user_management.url,
        service_token=user_management.internal_service_token,
    )
    public_key = settings.jwt_settings.public_key
    legacy_token_verifier = LegacyAttemptTokenVerifier(CandidateInterviewTokenVerifier(public_key=public_key))
    context_loader = ContextLoader(
        [
            ContextSource(CoreSessionTokenVerifier(public_key), core_context_client),
            ContextSource(legacy_token_verifier, legacy_context_client),
        ]
    )

    completion_publisher = CompletionPublisher(storage.completion_outbox, completed_publisher, clock)
    cv_loader = CvLoader(cv_repository)
    # Reports and feedback are read only by user management, so they always belong to the old path.
    report_loader = ReportLoader(
        legacy_context_client, storage.events, storage.assessments, assessment_text_writer, clock
    )

    return AppContainer(
        interview_session_service=InterviewSessionService(
            context_loader,
            lock,
            storage.events,
            cv_loader,
            EvidenceRecorder(storage.events, evaluator, clock),
            InterviewerTurn(storage.events, interviewer, cv_loader, completion_publisher, clock),
            completion_publisher,
            clock,
        ),
        connection_watch_service=ConnectionWatchService(storage.events, settings.interview_connection_check_seconds),
        assessment_report_service=AssessmentReportService(report_loader, storage.assessments, clock),
        candidate_feedback_service=CandidateFeedbackService(report_loader, storage.feedback, feedback_writer, clock),
        template_draft_service=TemplateDraftService(spec_drafter),
        data_erasure_service=DataErasureService(lock, storage.session_data),
        completion_dispatcher=CompletionOutboxDispatcher(storage.completion_outbox, completed_publisher),
        completed_publisher=completed_publisher,
    )
