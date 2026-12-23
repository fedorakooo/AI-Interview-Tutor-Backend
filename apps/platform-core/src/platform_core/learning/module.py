"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from ai_providers import AiModels, AiProviderSettings
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.public import IInterviewUsage
from platform_core.config import Settings
from platform_core.learning.catalogue_file import read_source_catalogue
from platform_core.learning.links import CheckLinks, HttpLinkProbe
from platform_core.learning.loading import LoadSources
from platform_core.learning.matching import MatchTopics, RequestMatches
from platform_core.learning.report_sources import GetReportSources
from platform_core.learning.routes import create_report_sources_router, create_source_preferences_router
from platform_core.learning.topic_matcher import AiTopicMatcher
from platform_core.learning.unit_of_work import LearningUnitOfWork
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.messaging.consumer import Subscription


@dataclass(frozen=True)
class LearningModule:
    router: APIRouter
    background_tasks: Sequence[BackgroundTask]
    subscription: Subscription


def build_learning(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
    usage: IInterviewUsage,
    clock: Clock = utc_now,
) -> LearningModule:
    def unit_of_work() -> LearningUnitOfWork:
        return LearningUnitOfWork(session_factory)

    def service_unit_of_work() -> LearningUnitOfWork:
        return LearningUnitOfWork(service_session_factory)

    # A missing key does not stop Core. The reports then show only the sources of their exact topics.
    models = AiModels(settings.learning.match_models, AiProviderSettings())
    matcher = AiTopicMatcher(models, settings.learning.match_timeout_seconds)

    router = APIRouter(prefix="/api/v1")
    router.include_router(create_report_sources_router(GetReportSources(unit_of_work)))
    router.include_router(create_source_preferences_router(unit_of_work))
    return LearningModule(
        router=router,
        background_tasks=(
            BackgroundTask(
                "source catalogue", LoadSources(unit_of_work, read_source_catalogue, clock), interval_seconds=3600
            ),
            BackgroundTask(
                "source matches", MatchTopics(service_unit_of_work, matcher, usage, clock), interval_seconds=5
            ),
            BackgroundTask("source links", CheckLinks(unit_of_work, HttpLinkProbe(), clock), interval_seconds=60),
        ),
        subscription=RequestMatches(LearningUnitOfWork.sharing, clock).subscription(
            settings.rabbitmq.source_matches_queue_name
        ),
    )
