from dataclasses import dataclass
from uuid import UUID

from contracts.interview import InterviewLanguage, InterviewLevel
from sqlalchemy import select

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.models import (
    InterviewSessionORM,
    TrainingTemplateORM,
    TrainingTemplateVersionORM,
)
from platform_core.training.adapters.repository import CatalogueRepository


@dataclass(frozen=True, kw_only=True)
class SessionTemplate:
    """Where the topics of a session come from.

    ``catalogue_key`` is only in a session from a system template. ``template_id`` is empty when the topics come from a
    pasted text.
    """

    workspace_id: UUID
    user_id: UUID
    level: InterviewLevel
    language: InterviewLanguage
    template_id: UUID | None
    catalogue_key: str | None

    def get_topic_key(self, topic_id: str) -> str:
        """The id of a topic is unique only within its template, so another template can use it for another subject."""
        if self.template_id is None:
            return topic_id
        return build_catalogue_topic_key(self.catalogue_key or str(self.template_id), topic_id)


def build_catalogue_topic_key(template_key: str, topic_id: str) -> str:
    return f"{template_key}.{topic_id}"


async def get_session_template(session_id: UUID, uow: SqlAlchemyUnitOfWork) -> SessionTemplate | None:
    """Check no access. An erased session looks missing."""
    found = await uow.session.execute(
        select(
            InterviewSessionORM.workspace_id,
            InterviewSessionORM.user_id,
            InterviewSessionORM.context["level"].astext.label("level"),
            InterviewSessionORM.context["language"].astext.label("language"),
            TrainingTemplateORM.id.label("template_id"),
            TrainingTemplateORM.catalogue_key,
        )
        .outerjoin(TrainingTemplateVersionORM, TrainingTemplateVersionORM.id == InterviewSessionORM.template_version_id)
        .outerjoin(TrainingTemplateORM, TrainingTemplateORM.id == TrainingTemplateVersionORM.template_id)
        .where(
            InterviewSessionORM.id == session_id,
            InterviewSessionORM.user_id.is_not(None),
            InterviewSessionORM.context.is_not(None),
        )
    )
    row = found.one_or_none()
    if row is None:
        return None
    return SessionTemplate(
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        level=InterviewLevel(row.level),
        language=InterviewLanguage(row.language),
        template_id=row.template_id,
        catalogue_key=row.catalogue_key,
    )


async def get_catalogue_topic_names(language: InterviewLanguage, uow: SqlAlchemyUnitOfWork) -> dict[str, str]:
    """Return every topic of the system templates by its key. The name starts with the title of the template."""
    return {
        build_catalogue_topic_key(entry.key, topic.id): f"{content.title_in(language)}: {topic.texts[language].skill}"
        for entry in await CatalogueRepository(uow.session).find()
        for content in [entry.current.content]
        for topic in content.topics
    }
