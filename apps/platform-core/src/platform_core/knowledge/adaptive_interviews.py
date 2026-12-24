"""An interview about the gaps of the profile. The person starts it like an interview from a pasted text."""

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final, Self
from uuid import UUID

from contracts.interview import InterviewLanguage, InterviewLevel
from pydantic import BaseModel

from platform_core.knowledge.adaptive import Proposal, Refusal, propose_skills
from platform_core.knowledge.entities import Gap, Result, Skill
from platform_core.knowledge.interfaces import IKnowledgeUnitOfWork
from platform_core.knowledge.profile import GetKnowledgeProfile
from platform_core.training.public import (
    ChosenTopic,
    ChosenTopics,
    IInterviewDrafts,
    InterviewDraftResponse,
    SessionNotFoundError,
    TopicReasons,
    get_catalogue_topic_names,
    get_own_session,
    get_topic_reasons,
)
from platform_core.workspaces.public import Permission, require_access

TITLES: Final = {InterviewLanguage.EN: "Adaptive interview", InterviewLanguage.RU: "Адаптивное интервью"}


class AdaptiveInterviewUnavailableError(Exception):
    def __init__(self, reason: Refusal) -> None:
        super().__init__("Take a usual training first")
        self.reason = reason.value


class TopicReason(BaseModel):
    """Why a topic is in an adaptive interview: the state of the skill at the moment of the choice."""

    skill_key: str
    name: str
    reason: Gap
    level: Result
    score: int | None
    checked_at: datetime | None

    @classmethod
    def from_skill(cls, skill: Skill, name: str | None = None) -> Self:
        assert skill.gap is not None
        return cls(
            skill_key=skill.key,
            name=name or skill.name,
            reason=skill.gap,
            level=skill.level,
            score=skill.score,
            checked_at=skill.checked_at,
        )


class ChosenTopicReason(TopicReason):
    topic_id: str


def read_reasons(reasons: TopicReasons) -> list[ChosenTopicReason]:
    return [ChosenTopicReason.model_validate({**reason, "topic_id": key}) for key, reason in sorted(reasons.items())]


class ProposeAdaptiveInterview:
    def __init__(self, get_profile: GetKnowledgeProfile) -> None:
        self._get_profile = get_profile

    async def __call__(self, workspace_id: UUID, user_id: UUID, names: Mapping[str, str] | None = None) -> Proposal:
        return propose_skills(await self._get_profile(workspace_id, user_id), names)


class DraftAdaptiveInterview:
    def __init__(
        self,
        unit_of_work: Callable[[], IKnowledgeUnitOfWork],
        propose: ProposeAdaptiveInterview,
        drafts: IInterviewDrafts,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._propose = propose
        self._drafts = drafts

    async def __call__(
        self, workspace_id: UUID, user_id: UUID, level: InterviewLevel, language: InterviewLanguage
    ) -> tuple[InterviewDraftResponse, list[ChosenTopicReason]]:
        """Raises AdaptiveInterviewUnavailableError before any call of a model."""
        async with self._unit_of_work() as uow:
            names = await get_catalogue_topic_names(language, uow)
        proposal = await self._propose(workspace_id, user_id, names)
        if proposal.refusal is not None:
            raise AdaptiveInterviewUnavailableError(proposal.refusal)
        draft = await self._drafts.create(
            workspace_id,
            user_id,
            ChosenTopics(
                title=TITLES[language],
                level=level,
                language=language,
                topics=[_to_topic(skill, names) for skill in proposal.skills],
            ),
        )
        return InterviewDraftResponse.from_draft(draft), read_reasons(draft.topic_reasons or {})


class GetTopicReasons:
    def __init__(self, unit_of_work: Callable[[], IKnowledgeUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> list[ChosenTopicReason]:
        """Raises SessionNotFoundError, also for an interview of another person."""
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            if await get_own_session(workspace_id, user_id, session_id, uow) is None:
                raise SessionNotFoundError()
            return read_reasons(await get_topic_reasons(session_id, uow))


def _to_topic(skill: Skill, names: Mapping[str, str]) -> ChosenTopic:
    reason: dict[str, Any] = TopicReason.from_skill(skill, names.get(skill.key)).model_dump(mode="json")
    return ChosenTopic(name=reason["name"], reason=reason)
