from abc import ABC, abstractmethod
from uuid import UUID

from pydantic import SecretStr

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.entities import Invitation, Workspace


class IWorkspaceStep(ABC):
    """What another module does together with a change of a workspace, for example Billing with the seats.

    A step runs after the change is written and in the same transaction, so ``count_seats`` already includes it. If
    the step raises, the change is undone. An existing workspace is locked, so no other change of its members or
    invitations runs at the same time.
    """

    @abstractmethod
    async def workspace_created(self, workspace: Workspace, uow: SqlAlchemyUnitOfWork) -> None:
        """Also called for the personal workspace, in the transaction of the registration."""

    @abstractmethod
    async def workspace_closed(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """``user_id`` is the owner who closes the organization."""

    @abstractmethod
    async def invitation_created(self, invitation: Invitation, uow: SqlAlchemyUnitOfWork) -> None: ...

    @abstractmethod
    async def member_joined(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """An accepted invitation gives its seat to the member, so it does not take another one."""

    @abstractmethod
    async def member_added(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """TEMP(step-5.12): follows ``member_joined`` when the old route adds a person without an invitation."""

    @abstractmethod
    async def member_left(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...


class IInvitationSender(ABC):
    """Delivers an invitation to its address. Notifications implements it with an email."""

    @abstractmethod
    async def send(
        self, invitation: Invitation, workspace_name: str, token: SecretStr, uow: SqlAlchemyUnitOfWork
    ) -> None:
        """Store the message in the transaction of the invitation. The token is a secret, so the task is sensitive."""
