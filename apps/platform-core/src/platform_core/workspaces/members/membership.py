"""How a person enters and leaves an organization. The caller holds the lock of the workspace.

The steps of the other modules change protected rows, and a person who accepts an invitation has passed no
``require_access``, so both functions open the workspace themselves.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from platform_core.platform.db.workspace_isolation import enter_workspace
from platform_core.workspaces.entities import Member, MemberStatus, WorkspaceRole
from platform_core.workspaces.errors import AlreadyMemberError
from platform_core.workspaces.steps import IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


async def join(
    uow: WorkspacesUnitOfWork,
    workspace_id: UUID,
    user_id: UUID,
    role: WorkspaceRole,
    steps: Sequence[IWorkspaceStep],
    *,
    actor_user_id: UUID,
) -> Member:
    former = await uow.workspaces.get_member(workspace_id, user_id)
    if former is not None and former.status == MemberStatus.ACTIVE:
        raise AlreadyMemberError()
    member = Member(workspace_id, user_id, role, joined_at=datetime.now(UTC))
    await uow.workspaces.save_member(member)
    record_member_change(uow, "workspace.member_joined", member, actor_user_id, role=role)
    await uow.legacy_copy.refresh(workspace_id)
    await enter_workspace(workspace_id, uow.session)
    for step in steps:
        await step.member_joined(workspace_id, user_id, uow)
    return member


async def leave(
    uow: WorkspacesUnitOfWork, member: Member, steps: Sequence[IWorkspaceStep], *, actor_user_id: UUID
) -> None:
    member.status, member.left_at = MemberStatus.INACTIVE, datetime.now(UTC)
    await uow.workspaces.save_member(member)
    record_member_change(uow, "workspace.member_removed", member, actor_user_id, role=member.role)
    await uow.legacy_copy.refresh(member.workspace_id)
    await enter_workspace(member.workspace_id, uow.session)
    for step in steps:
        await step.member_left(member.workspace_id, member.user_id, uow)


def record_member_change(
    uow: WorkspacesUnitOfWork, action: str, member: Member, actor_user_id: UUID, **details: str
) -> None:
    uow.audit.record(
        action,
        actor_user_id=actor_user_id,
        target_type="user",
        target_id=member.user_id,
        workspace_id=member.workspace_id,
        details=details,
    )
