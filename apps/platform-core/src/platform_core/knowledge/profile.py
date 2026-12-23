from collections.abc import Callable
from uuid import UUID

from platform_core.knowledge.dictionary import SkillDictionary
from platform_core.knowledge.entities import Skill, build_profile
from platform_core.knowledge.interfaces import IKnowledgeUnitOfWork
from platform_core.platform.clock import Clock
from platform_core.workspaces.public import Permission, require_access


class GetKnowledgeProfile:
    """A person reads only their own profile. It includes self-trainings, so an administrator has no access to it."""

    def __init__(
        self, unit_of_work: Callable[[], IKnowledgeUnitOfWork], dictionary: SkillDictionary, clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._dictionary = dictionary
        self._clock = clock

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> list[Skill]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            evidence = await uow.profiles.find_evidence(workspace_id, user_id)
        return build_profile(evidence, self._dictionary, self._clock())
