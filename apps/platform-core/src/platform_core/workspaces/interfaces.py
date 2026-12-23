from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from platform_core.workspaces.entities import Invitation, Member, Workspace, WorkspaceAccess


class IWorkspaceRepository(ABC):
    @abstractmethod
    async def get(self, workspace_id: UUID, *, for_update: bool = False) -> Workspace | None: ...

    @abstractmethod
    async def hold(self, workspace_id: UUID) -> Workspace | None:
        """Lock the workspace against transactions that get it with ``for_update``, but not against other holders."""

    @abstractmethod
    async def get_many(self, workspace_ids: Iterable[UUID]) -> list[Workspace]: ...

    @abstractmethod
    async def get_personal(self, user_id: UUID) -> Workspace | None: ...

    @abstractmethod
    async def find_by_member(self, user_id: UUID) -> list[WorkspaceAccess]:
        """Return the open workspaces of an active member: the personal one first, then from the oldest."""

    @abstractmethod
    async def add(self, workspace: Workspace) -> None:
        """Store the workspace together with the membership of its owner."""

    @abstractmethod
    async def save(self, workspace: Workspace) -> None: ...

    @abstractmethod
    async def delete_personal(self, user_id: UUID) -> None: ...

    @abstractmethod
    async def find_organization_ids(self) -> list[UUID]:
        """Return the closed ones too."""

    @abstractmethod
    async def has_open_organization(self) -> bool:
        """Until the end of the transaction, no other transaction gets an answer."""

    @abstractmethod
    async def owns_organization(self, user_id: UUID) -> bool:
        """Tell also about a closed one."""

    @abstractmethod
    async def delete(self, workspace_id: UUID) -> None: ...

    @abstractmethod
    async def find_former_members(self, workspace_id: UUID, left_before: datetime) -> list[UUID]: ...

    @abstractmethod
    async def get_member(self, workspace_id: UUID, user_id: UUID) -> Member | None:
        """Return the membership, also an inactive one."""

    @abstractmethod
    async def get_active_members(self, workspace_id: UUID) -> list[Member]: ...

    @abstractmethod
    async def save_member(self, member: Member) -> None:
        """Add or change a membership."""

    @abstractmethod
    async def count_seats(self, workspace_id: UUID, now: datetime) -> int:
        """Count the active members and the invitations that can still be accepted."""


class IInvitationRepository(ABC):
    @abstractmethod
    async def delete_by_email(self, email: str) -> None:
        """Delete the invitations of all workspaces to this address, whatever their status is."""

    @abstractmethod
    async def get(self, workspace_id: UUID, invitation_id: UUID) -> Invitation | None: ...

    @abstractmethod
    async def get_by_token_hash(self, token_hash: str) -> Invitation | None: ...

    @abstractmethod
    async def get_active(self, workspace_id: UUID, now: datetime) -> list[Invitation]:
        """Return the invitations that can still be accepted."""

    @abstractmethod
    async def add(self, invitation: Invitation) -> None: ...

    @abstractmethod
    async def save(self, invitation: Invitation) -> None: ...

    @abstractmethod
    async def expire(self, workspace_id: UUID, now: datetime) -> None:
        """Give the late invitations their final status, so their addresses can be invited again."""

    @abstractmethod
    async def revoke_pending(self, workspace_id: UUID, email: str | None = None) -> None:
        """Revoke every pending invitation, or only the one of this address."""
