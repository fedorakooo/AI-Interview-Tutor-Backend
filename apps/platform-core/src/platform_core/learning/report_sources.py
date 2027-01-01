from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from platform_core.assessment.public import get_weak_topics
from platform_core.learning.entities import Source, order_sources
from platform_core.learning.interfaces import ILearningUnitOfWork
from platform_core.training.public import SessionNotFoundError, get_catalogue_topic_names, get_session_template
from platform_core.workspaces.public import Permission, require_access


@dataclass(frozen=True)
class TopicSources:
    """``matched_title`` names the close topic that the sources are about. It is empty for the sources of the topic."""

    topic_id: str
    title: str
    matched_title: str | None
    sources: Sequence[Source]


class GetReportSources:
    """Reads only stored data. A topic whose close topic is not known yet has no sources."""

    def __init__(self, unit_of_work: Callable[[], ILearningUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> list[TopicSources]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            session = await get_session_template(session_id, uow)
            if session is None or (session.workspace_id, session.user_id) != (workspace_id, user_id):
                raise SessionNotFoundError()
            weak = await get_weak_topics(session_id, uow)
            if not weak:
                return []
            keys = {item.topic_id: session.get_topic_key(item.topic_id) for item in weak}
            matches = await uow.matches.find(keys.values(), session.level, session.language)
            matched = {key: item.matched_key for key, item in matches.items() if item.matched_key is not None}
            found = await uow.sources.find({*keys.values(), *matched.values()}, session.level, session.language)
            names = await get_catalogue_topic_names(session.language, uow) if matched else {}
            preferred = await uow.preferences.get(user_id)

        topics = []
        for item in weak:
            key, matched_title = keys[item.topic_id], None
            sources = found.get(key, [])
            close = matched.get(key)
            if not sources and close in found and close in names:
                sources, matched_title = found[close], names[close]
            topics.append(TopicSources(item.topic_id, item.title, matched_title, order_sources(sources, preferred)))
        return topics
