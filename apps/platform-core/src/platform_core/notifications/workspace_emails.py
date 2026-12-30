from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

from contracts.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

from platform_core.identity.public import get_accounts
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.workspaces.public import (
    WorkspaceNotFoundError,
    WorkspaceRole,
    get_active_member_ids,
    get_open_workspace,
)

# The body holds an address, so a message that nobody could publish must not stay.
EMAIL_LIFETIME = timedelta(days=1)
MANAGERS = (WorkspaceRole.OWNER, WorkspaceRole.ADMIN)


class IWorkspaceEmails(ABC):
    """Writes to people of one workspace in the transaction of the caller. No setting of the recipient is checked.

    Only active members with a verified address get an email, and nobody does after the workspace is closed.
    ``workspace_name`` is added to ``params``. ``key`` names the occasion, so a repeated email gets the same message id
    and is sent once.
    """

    @abstractmethod
    async def send_to_members(
        self,
        workspace_id: UUID,
        user_ids: Collection[UUID],
        template: EmailTemplate,
        params: Mapping[str, str],
        uow: SqlAlchemyUnitOfWork,
        *,
        key: str,
    ) -> None: ...

    @abstractmethod
    async def send_to_managers(
        self,
        workspace_id: UUID,
        template: EmailTemplate,
        params: Mapping[str, str],
        uow: SqlAlchemyUnitOfWork,
        *,
        key: str,
    ) -> None:
        """Write to the owner and the admins."""


class WorkspaceEmails(IWorkspaceEmails):
    def __init__(self, queue: str) -> None:
        self._queue = queue

    async def send_to_members(
        self,
        workspace_id: UUID,
        user_ids: Collection[UUID],
        template: EmailTemplate,
        params: Mapping[str, str],
        uow: SqlAlchemyUnitOfWork,
        *,
        key: str,
    ) -> None:
        chosen = set(user_ids)
        members = [item for item in await get_active_member_ids(workspace_id, uow) if item in chosen]
        await self._send(workspace_id, members, template, params, uow, key)

    async def send_to_managers(
        self,
        workspace_id: UUID,
        template: EmailTemplate,
        params: Mapping[str, str],
        uow: SqlAlchemyUnitOfWork,
        *,
        key: str,
    ) -> None:
        managers = await get_active_member_ids(workspace_id, uow, MANAGERS)
        await self._send(workspace_id, managers, template, params, uow, key)

    async def _send(
        self,
        workspace_id: UUID,
        user_ids: Collection[UUID],
        template: EmailTemplate,
        params: Mapping[str, str],
        uow: SqlAlchemyUnitOfWork,
        key: str,
    ) -> None:
        try:
            workspace = await get_open_workspace(workspace_id, uow)
        except WorkspaceNotFoundError:
            return
        accounts = await get_accounts(user_ids, uow)
        outbox, expires_at = SqlAlchemyOutbox(uow.session), datetime.now(UTC) + EMAIL_LIFETIME
        for account in accounts.values():
            # An address that is not verified can belong to another person.
            if account.is_blocked or not account.is_email_verified:
                continue
            email = SendEmailRequested(
                message_id=uuid5(workspace_id, f"{template}:{key}:{account.id}"),
                to=account.email,
                template=template,
                params={**params, "workspace_name": workspace.name},
                category=EmailCategory.SERVICE,
                expires_at=expires_at,
            )
            await outbox.add_task(self._queue, email, email.message_id, secret_expires_at=expires_at)
