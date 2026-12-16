import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from pydantic import SecretStr

from platform_core.identity.public import find_account, get_account
from platform_core.workspaces.access import require_access
from platform_core.workspaces.entities import (
    Invitation,
    InvitationStatus,
    MemberStatus,
    WorkspaceAccess,
    WorkspaceRole,
    WorkspaceStatus,
)
from platform_core.workspaces.errors import (
    AlreadyMemberError,
    EmailNotVerifiedError,
    InvitationAlreadyExistsError,
    InvitationEmailMismatchError,
    InvitationExpiredError,
    InvitationNotFoundError,
    InvitationNotPendingError,
)
from platform_core.workspaces.members.membership import join
from platform_core.workspaces.policies import INVITATION_LIFETIME, Permission, permission_over
from platform_core.workspaces.steps import IInvitationSender, IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


@dataclass(frozen=True)
class CreatedInvitation:
    """The only moment when the token is known."""

    invitation: Invitation
    token: SecretStr


class CreateInvitation:
    def __init__(
        self,
        unit_of_work: Callable[[], WorkspacesUnitOfWork],
        steps: Sequence[IWorkspaceStep],
        sender: IInvitationSender | None,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps
        self._sender = sender

    async def __call__(self, workspace_id: UUID, user_id: UUID, email: str, role: WorkspaceRole) -> CreatedInvitation:
        token, now = secrets.token_urlsafe(32), datetime.now(UTC)
        invitation = Invitation(
            workspace_id=workspace_id,
            email=normalize_email(email),
            role=role,
            token_hash=hash_token(token),
            created_at=now,
            expires_at=now + INVITATION_LIFETIME,
        )
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, permission_over(role), uow, for_update=True)
            await _check_address_is_free(uow, workspace_id, email, now)
            await uow.invitations.add(invitation)
            _record(uow, "workspace.invitation_created", invitation, user_id)
            for step in self._steps:
                await step.invitation_created(invitation, uow)
            if self._sender is not None:
                await self._sender.send(invitation, access.workspace.name, SecretStr(token), uow)
        return CreatedInvitation(invitation, SecretStr(token))


class ListInvitations:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> list[Invitation]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_MEMBERS, uow)
            return await uow.invitations.get_active(workspace_id, datetime.now(UTC))


class RevokeInvitation:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, invitation_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_MEMBERS, uow, for_update=True)
            invitation = await uow.invitations.get(workspace_id, invitation_id)
            if invitation is None:
                raise InvitationNotFoundError()
            await require_access(workspace_id, user_id, permission_over(invitation.role), uow)
            if invitation.status != InvitationStatus.PENDING:
                raise InvitationNotPendingError()
            invitation.status = InvitationStatus.REVOKED
            await uow.invitations.save(invitation)
            _record(uow, "workspace.invitation_revoked", invitation, user_id)


class AcceptInvitation:
    """Needs the token and an account whose verified address is the address of the invitation."""

    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork], steps: Sequence[IWorkspaceStep]) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps

    async def __call__(self, token: str, user_id: UUID) -> WorkspaceAccess:
        async with self._unit_of_work() as uow:
            found = await uow.invitations.get_by_token_hash(hash_token(token))
            # The lock also keeps the address and its verification as they are until the end.
            account = await get_account(user_id, uow, for_update=True)
            if found is None or account is None:
                raise InvitationNotFoundError()
            if normalize_email(account.email) != found.email:
                raise InvitationEmailMismatchError()
            if not account.is_email_verified:
                raise EmailNotVerifiedError()
            workspace = await uow.workspaces.get(found.workspace_id, for_update=True)
            # The invitation could change before the workspace was locked.
            invitation = await uow.invitations.get(found.workspace_id, found.id)
            if workspace is None or workspace.status != WorkspaceStatus.ACTIVE or invitation is None:
                raise InvitationNotFoundError()
            if invitation.status == InvitationStatus.EXPIRED or invitation.expires_at <= datetime.now(UTC):
                raise InvitationExpiredError()
            if invitation.status != InvitationStatus.PENDING:
                raise InvitationNotPendingError()
            invitation.status = InvitationStatus.ACCEPTED
            await uow.invitations.save(invitation)
            _record(uow, "workspace.invitation_accepted", invitation, user_id)
            member = await join(uow, workspace.id, user_id, invitation.role, self._steps, actor_user_id=user_id)
        return WorkspaceAccess(workspace, member.role)


async def _check_address_is_free(uow: WorkspacesUnitOfWork, workspace_id: UUID, email: str, now: datetime) -> None:
    await uow.invitations.expire(workspace_id, now)
    if normalize_email(email) in {item.email for item in await uow.invitations.get_active(workspace_id, now)}:
        raise InvitationAlreadyExistsError()
    if account := await find_account(email, uow):
        member = await uow.workspaces.get_member(workspace_id, account.id)
        if member is not None and member.status == MemberStatus.ACTIVE:
            raise AlreadyMemberError()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_token(token: str) -> str:
    """The token is long and random, so a plain hash cannot be guessed."""
    return sha256(token.encode()).hexdigest()


def _record(uow: WorkspacesUnitOfWork, action: str, invitation: Invitation, user_id: UUID) -> None:
    uow.audit.record(
        action,
        actor_user_id=user_id,
        target_type="workspace_invitation",
        target_id=invitation.id,
        workspace_id=invitation.workspace_id,
        details={"role": invitation.role},
    )
