from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.knowledge.adaptive_interviews import (
    DraftAdaptiveInterview,
    GetTopicReasons,
    ProposeAdaptiveInterview,
)
from platform_core.knowledge.adaptive_routes import KNOWLEDGE_ERRORS, create_adaptive_router
from platform_core.knowledge.dictionary import read_skill_dictionary
from platform_core.knowledge.erasure import DeleteEmptyProfiles
from platform_core.knowledge.profile import GetKnowledgeProfile
from platform_core.knowledge.recording import RecordReport
from platform_core.knowledge.routes import create_profile_router
from platform_core.knowledge.unit_of_work import KnowledgeUnitOfWork
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.errors import ErrorTable
from platform_core.platform.messaging.consumer import Subscription
from platform_core.training.public import IInterviewDrafts
from platform_core.workspaces.public import IRetentionStep


@dataclass(frozen=True)
class KnowledgeModule:
    router: APIRouter
    errors: ErrorTable
    subscription: Subscription
    retention_step: IRetentionStep


def build_knowledge(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    drafts: IInterviewDrafts,
    clock: Clock = utc_now,
) -> KnowledgeModule:
    def unit_of_work() -> KnowledgeUnitOfWork:
        return KnowledgeUnitOfWork(session_factory)

    dictionary = read_skill_dictionary()
    router = APIRouter(prefix="/api/v1")
    get_profile = GetKnowledgeProfile(unit_of_work, dictionary, clock)
    router.include_router(create_profile_router(get_profile))
    propose = ProposeAdaptiveInterview(get_profile)
    router.include_router(
        create_adaptive_router(
            propose, DraftAdaptiveInterview(unit_of_work, propose, drafts), GetTopicReasons(unit_of_work)
        )
    )
    return KnowledgeModule(
        router=router,
        errors=KNOWLEDGE_ERRORS,
        subscription=RecordReport(KnowledgeUnitOfWork.sharing, dictionary, clock).subscription(
            settings.rabbitmq.knowledge_profiles_queue_name
        ),
        retention_step=DeleteEmptyProfiles(KnowledgeUnitOfWork.sharing),
    )
