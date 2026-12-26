from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from platform_core.knowledge.entities import SkillEvidence
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class IProfileRepository(ABC):
    @abstractmethod
    async def replace_evidence(
        self, workspace_id: UUID, user_id: UUID, session_id: UUID, evidence: Sequence[SkillEvidence], now: datetime
    ) -> None:
        """Make the evidence of one interview equal to this. The profile appears with its first interview.

        The caller holds the account, so two interviews of one person never change the profile at the same time.
        """

    @abstractmethod
    async def find_evidence(self, workspace_id: UUID, user_id: UUID) -> list[SkillEvidence]:
        """Return all evidence of one person in one workspace, in no special order."""

    @abstractmethod
    async def delete_empty(self, workspace_id: UUID) -> None:
        """Delete the profiles without skills, except the ones that a report is changing now.

        The next report of the person creates the profile again.
        """


class IKnowledgeUnitOfWork(SqlAlchemyUnitOfWork):
    @property
    @abstractmethod
    def profiles(self) -> IProfileRepository: ...
