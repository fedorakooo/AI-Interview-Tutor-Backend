from collections.abc import Callable
from typing import Self
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.identity.public import CurrentUser
from platform_core.learning.entities import SourceFormat
from platform_core.learning.interfaces import ILearningUnitOfWork
from platform_core.learning.report_sources import GetReportSources, TopicSources
from platform_core.workspaces.public import ACCESS_RESPONSES


class SourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    url: str
    title: str
    format: SourceFormat
    level: InterviewLevel
    language: InterviewLanguage


class TopicSourcesResponse(BaseModel):
    """``matched_title`` names the close topic of the catalogue when the sources are not exactly about this one."""

    topic_id: str
    title: str
    is_approximate: bool
    matched_title: str | None
    sources: list[SourceResponse]

    @classmethod
    def from_topic(cls, topic: TopicSources) -> Self:
        return cls(
            topic_id=topic.topic_id,
            title=topic.title,
            is_approximate=topic.matched_title is not None,
            matched_title=topic.matched_title,
            sources=[SourceResponse.model_validate(item) for item in topic.sources],
        )


class ReportSourcesResponse(BaseModel):
    topics: list[TopicSourcesResponse]


class SourcePreferences(BaseModel):
    """The preferred format comes first. The other formats stay in the list."""

    preferred_format: SourceFormat | None


def create_report_sources_router(get_sources: GetReportSources) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/interview-sessions", tags=["Learning sources"])

    @router.get("/{session_id}/sources", responses=ACCESS_RESPONSES)
    async def get_report_sources(
        workspace_id: UUID, session_id: UUID, user: CurrentUser, response: Response
    ) -> ReportSourcesResponse:
        """Return the weak topics of the own report with links from the catalogue.

        A topic can have no links. Those of a close topic can appear a little later than the report.
        """
        topics = await get_sources(workspace_id, user.user_id, session_id)
        response.headers["Cache-Control"] = "no-store"
        return ReportSourcesResponse(topics=[TopicSourcesResponse.from_topic(item) for item in topics])

    return router


def create_source_preferences_router(unit_of_work: Callable[[], ILearningUnitOfWork]) -> APIRouter:
    router = APIRouter(prefix="/users/me/source-preferences", tags=["Learning sources"])

    @router.get("")
    async def get_my_source_preferences(user: CurrentUser) -> SourcePreferences:
        async with unit_of_work() as uow:
            return SourcePreferences(preferred_format=await uow.preferences.get(user.user_id))

    @router.put("")
    async def replace_my_source_preferences(user: CurrentUser, body: SourcePreferences) -> SourcePreferences:
        async with unit_of_work() as uow:
            await uow.preferences.save(user.user_id, body.preferred_format)
        return body

    return router
