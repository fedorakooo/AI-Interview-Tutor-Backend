from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from ai_providers import AiModels
from jwt_handler.handlers import CandidateInterviewTokenVerifier
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorCollection
from redis.asyncio import Redis
from src.agents.answer_evaluator.agent import AnswerEvaluator
from src.agents.assessment_writer.agent import AssessmentTextWriter
from src.agents.feedback_writer.agent import FeedbackWriter
from src.agents.interviewer.agent import InterviewerAgent
from src.agents.spec_drafter.agent import SpecDrafter
from src.application.interfaces.assessment_report_service import IAssessmentReportService
from src.application.interfaces.candidate_feedback_service import ICandidateFeedbackService
from src.application.interfaces.data_erasure_service import IDataErasureService
from src.application.interfaces.interview_session_service import IInterviewSessionService
from src.application.interfaces.template_draft_service import ITemplateDraftService
from src.application.services.assessment_report_service import AssessmentReportService
from src.application.services.candidate_feedback_service import CandidateFeedbackService
from src.application.services.completion_outbox_dispatcher import CompletionOutboxDispatcher
from src.application.services.completion_publisher import CompletionPublisher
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
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.domain.interfaces.session.session_lock import ISessionLock
from src.domain.interfaces.session.session_presence import ISessionPresence
from src.infrastructure.jwt.core_session_token_verifier import CoreSessionTokenVerifier
from src.infrastructure.jwt.legacy_attempt_token_verifier import LegacyAttemptTokenVerifier
from src.infrastructure.mongo.repositories.assessment_repository import AssessmentRepository
from src.infrastructure.mongo.repositories.completion_outbox_repository import CompletionOutboxRepository
from src.infrastructure.mongo.repositories.feedback_repository import FeedbackRepository
from src.infrastructure.mongo.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.mongo.repositories.session_data_repository import SessionDataRepository
from src.infrastructure.platform_core.candidate_cv_client import CandidateCvClient
from src.infrastructure.platform_core.interview_context_client import CoreInterviewContextClient
from src.infrastructure.rabbitmq.assessment_completed_publisher import AssessmentCompletedPublisher
from src.infrastructure.redis.session_lock import SessionLock
from src.infrastructure.redis.session_presence import SessionPresence
from src.infrastructure.user_management.legacy_assessment_context_client import LegacyAssessmentContextClient


@dataclass
class AppContainer:
    interview_session_service: IInterviewSessionService
    assessment_report_service: IAssessmentReportService
    candidate_feedback_service: ICandidateFeedbackService
    template_draft_service: ITemplateDraftService
    data_erasure_service: IDataErasureService
    completion_dispatcher: CompletionOutboxDispatcher
    completed_publisher: IAssessmentCompletedPublisher
    index_creators: list[Callable[[], Awaitable[None]]]


def build_container(
    mongo_client: AsyncIOMotorClient,
    redis_client: Redis,
    http_client: httpx.AsyncClient,
    *,
    event_repository: IInterviewEventRepository | None = None,
    assessment_repository: IAssessmentRepository | None = None,
    feedback_repository: IFeedbackRepository | None = None,
    completion_outbox_repository: ICompletionOutboxRepository | None = None,
    session_data_repository: ISessionDataRepository | None = None,
    cv_repository: ICandidateCvRepository | None = None,
    lock: ISessionLock | None = None,
    presence: ISessionPresence | None = None,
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
    mongo_settings = settings.mongo_settings

    def collection(name: str) -> AsyncIOMotorCollection:
        return mongo_client[mongo_settings.db_name][name]

    def ai_models(specs: str) -> AiModels:
        return AiModels(specs, settings.ai_provider_settings)

    index_creators: list[Callable[[], Awaitable[None]]] = []

    if event_repository is None:
        mongo_event_repository = InterviewEventRepository(collection(mongo_settings.interview_events_collection_name))
        index_creators.append(mongo_event_repository.ensure_indexes)
        event_repository = mongo_event_repository
    if assessment_repository is None:
        mongo_assessment_repository = AssessmentRepository(
            collection(mongo_settings.interview_assessments_collection_name),
            collection(mongo_settings.interview_assessment_reviews_collection_name),
        )
        index_creators.append(mongo_assessment_repository.ensure_indexes)
        assessment_repository = mongo_assessment_repository
    if feedback_repository is None:
        mongo_feedback_repository = FeedbackRepository(collection(mongo_settings.interview_feedback_collection_name))
        index_creators.append(mongo_feedback_repository.ensure_indexes)
        feedback_repository = mongo_feedback_repository
    if completion_outbox_repository is None:
        mongo_outbox_repository = CompletionOutboxRepository(
            collection(mongo_settings.interview_completion_outbox_collection_name)
        )
        index_creators.append(mongo_outbox_repository.ensure_indexes)
        completion_outbox_repository = mongo_outbox_repository
    session_data_repository = session_data_repository or SessionDataRepository(
        events=collection(mongo_settings.interview_events_collection_name),
        assessments=collection(mongo_settings.interview_assessments_collection_name),
        reviews=collection(mongo_settings.interview_assessment_reviews_collection_name),
        feedback=collection(mongo_settings.interview_feedback_collection_name),
    )
    platform_core = settings.platform_core_settings
    cv_repository = cv_repository or CandidateCvClient(
        client=http_client, base_url=platform_core.url, service_token=platform_core.internal_service_token
    )
    lock = lock or SessionLock(redis_client)
    presence = presence or SessionPresence(redis_client)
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

    completion_publisher = CompletionPublisher(completion_outbox_repository, completed_publisher, clock)
    cv_loader = CvLoader(cv_repository)
    # Reports and feedback are read only by user management, so they always belong to the old path.
    report_loader = ReportLoader(
        legacy_context_client, event_repository, assessment_repository, assessment_text_writer, clock
    )

    return AppContainer(
        interview_session_service=InterviewSessionService(
            context_loader,
            lock,
            presence,
            event_repository,
            cv_loader,
            EvidenceRecorder(event_repository, evaluator, clock),
            InterviewerTurn(event_repository, interviewer, cv_loader, completion_publisher, clock),
            completion_publisher,
            clock,
        ),
        assessment_report_service=AssessmentReportService(report_loader, assessment_repository, clock),
        candidate_feedback_service=CandidateFeedbackService(report_loader, feedback_repository, feedback_writer, clock),
        template_draft_service=TemplateDraftService(spec_drafter),
        data_erasure_service=DataErasureService(lock, session_data_repository),
        completion_dispatcher=CompletionOutboxDispatcher(completion_outbox_repository, completed_publisher),
        completed_publisher=completed_publisher,
        index_creators=index_creators,
    )
