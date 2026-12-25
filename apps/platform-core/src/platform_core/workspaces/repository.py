from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.workspaces.entities import (
    Invitation,
    InvitationStatus,
    Member,
    MemberStatus,
    Workspace,
    WorkspaceAccess,
    WorkspaceKind,
    WorkspaceRole,
    WorkspaceStatus,
)
from platform_core.workspaces.interfaces import IInvitationRepository, IWorkspaceRepository
from platform_core.workspaces.models import WorkspaceInvitationORM, WorkspaceMemberORM, WorkspaceORM

# After a wait for a lock, the session must show the change of the other transaction and not the rows it read before.
FRESH = {"populate_existing": True}

# Any number that no other lock of the database uses.
ONLY_ORGANIZATION_LOCK = 6_100_001


class WorkspaceRepository(IWorkspaceRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, workspace_id: UUID, *, for_update: bool = False) -> Workspace | None:
        query = select(WorkspaceORM).where(WorkspaceORM.id == workspace_id)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query, execution_options=FRESH)
        return _to_workspace(row) if row else None

    async def hold(self, workspace_id: UUID) -> Workspace | None:
        # FOR KEY SHARE, the lock that the foreign keys of the other tables take too.
        query = select(WorkspaceORM).where(WorkspaceORM.id == workspace_id).with_for_update(read=True, key_share=True)
        row = await self._session.scalar(query, execution_options=FRESH)
        return _to_workspace(row) if row else None

    async def get_many(self, workspace_ids: Iterable[UUID]) -> list[Workspace]:
        rows = await self._session.scalars(select(WorkspaceORM).where(WorkspaceORM.id.in_(list(workspace_ids))))
        return [_to_workspace(row) for row in rows]

    async def get_personal(self, user_id: UUID) -> Workspace | None:
        row = await self._session.scalar(
            select(WorkspaceORM).where(
                WorkspaceORM.owner_user_id == user_id, WorkspaceORM.kind == WorkspaceKind.PERSONAL
            )
        )
        return _to_workspace(row) if row else None

    async def find_by_member(self, user_id: UUID) -> list[WorkspaceAccess]:
        rows = await self._session.execute(
            select(WorkspaceORM, WorkspaceMemberORM.role)
            .join(WorkspaceMemberORM, WorkspaceMemberORM.workspace_id == WorkspaceORM.id)
            .where(
                WorkspaceMemberORM.user_id == user_id,
                WorkspaceMemberORM.status == MemberStatus.ACTIVE,
                WorkspaceORM.status == WorkspaceStatus.ACTIVE,
            )
            .order_by(WorkspaceORM.kind != WorkspaceKind.PERSONAL, WorkspaceORM.created_at, WorkspaceORM.id)
        )
        return [WorkspaceAccess(_to_workspace(row), WorkspaceRole(role)) for row, role in rows]

    async def add(self, workspace: Workspace) -> None:
        self._session.add(
            WorkspaceORM(
                id=workspace.id,
                kind=workspace.kind,
                name=workspace.name,
                owner_user_id=workspace.owner_user_id,
                retention_days=workspace.retention_days,
                personal_features_enabled=workspace.personal_features_enabled,
                status=workspace.status,
                created_at=workspace.created_at,
            )
        )
        await self._session.flush()
        await self.save_member(
            Member(workspace.id, workspace.owner_user_id, WorkspaceRole.OWNER, joined_at=workspace.created_at)
        )

    async def save(self, workspace: Workspace) -> None:
        row = await self._session.get_one(WorkspaceORM, workspace.id)
        row.name = workspace.name
        row.owner_user_id = workspace.owner_user_id
        row.retention_days = workspace.retention_days
        row.personal_features_enabled = workspace.personal_features_enabled
        row.status = workspace.status
        row.closed_at = workspace.closed_at
        await self._session.flush()

    async def delete_personal(self, user_id: UUID) -> None:
        await self._session.execute(
            delete(WorkspaceORM).where(
                WorkspaceORM.owner_user_id == user_id, WorkspaceORM.kind == WorkspaceKind.PERSONAL
            )
        )

    async def find_organization_ids(self) -> list[UUID]:
        return list(
            await self._session.scalars(
                select(WorkspaceORM.id).where(WorkspaceORM.kind == WorkspaceKind.ORGANIZATION).order_by(WorkspaceORM.id)
            )
        )

    async def has_open_organization(self) -> bool:
        await self._session.execute(select(func.pg_advisory_xact_lock(ONLY_ORGANIZATION_LOCK)))
        found = await self._session.scalar(
            select(WorkspaceORM.id)
            .where(WorkspaceORM.kind == WorkspaceKind.ORGANIZATION, WorkspaceORM.status == WorkspaceStatus.ACTIVE)
            .limit(1)
        )
        return found is not None

    async def owns_organization(self, user_id: UUID) -> bool:
        found = await self._session.scalar(
            select(WorkspaceORM.id)
            .where(WorkspaceORM.owner_user_id == user_id, WorkspaceORM.kind == WorkspaceKind.ORGANIZATION)
            .limit(1)
        )
        return found is not None

    async def delete(self, workspace_id: UUID) -> None:
        await self._session.execute(
            delete(WorkspaceORM).where(WorkspaceORM.id == workspace_id).execution_options(synchronize_session=False)
        )

    async def find_former_members(self, workspace_id: UUID, left_before: datetime) -> list[UUID]:
        return list(
            await self._session.scalars(
                select(WorkspaceMemberORM.user_id).where(
                    WorkspaceMemberORM.workspace_id == workspace_id,
                    WorkspaceMemberORM.status == MemberStatus.INACTIVE,
                    WorkspaceMemberORM.left_at < left_before,
                )
            )
        )

    async def get_member(self, workspace_id: UUID, user_id: UUID) -> Member | None:
        row = await self._session.get(WorkspaceMemberORM, (workspace_id, user_id), populate_existing=True)
        return _to_member(row) if row else None

    async def get_active_members(self, workspace_id: UUID) -> list[Member]:
        rows = await self._session.scalars(
            select(WorkspaceMemberORM)
            .where(WorkspaceMemberORM.workspace_id == workspace_id, WorkspaceMemberORM.status == MemberStatus.ACTIVE)
            .order_by(WorkspaceMemberORM.joined_at, WorkspaceMemberORM.user_id)
        )
        return [_to_member(row) for row in rows]

    async def save_member(self, member: Member) -> None:
        await self._session.merge(
            WorkspaceMemberORM(
                workspace_id=member.workspace_id,
                user_id=member.user_id,
                role=member.role,
                status=member.status,
                joined_at=member.joined_at,
                left_at=member.left_at,
            )
        )
        await self._session.flush()

    async def count_seats(self, workspace_id: UUID, now: datetime) -> int:
        members = select(func.count()).where(
            WorkspaceMemberORM.workspace_id == workspace_id, WorkspaceMemberORM.status == MemberStatus.ACTIVE
        )
        invitations = select(func.count()).where(*_can_be_accepted(workspace_id, now))
        total = await self._session.scalar(select(members.scalar_subquery() + invitations.scalar_subquery()))
        return total or 0


class InvitationRepository(IInvitationRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, workspace_id: UUID, invitation_id: UUID) -> Invitation | None:
        return await self._find(
            WorkspaceInvitationORM.workspace_id == workspace_id, WorkspaceInvitationORM.id == invitation_id
        )

    async def get_by_token_hash(self, token_hash: str) -> Invitation | None:
        return await self._find(WorkspaceInvitationORM.token_hash == token_hash)

    async def get_active(self, workspace_id: UUID, now: datetime) -> list[Invitation]:
        rows = await self._session.scalars(
            select(WorkspaceInvitationORM)
            .where(*_can_be_accepted(workspace_id, now))
            .order_by(WorkspaceInvitationORM.created_at, WorkspaceInvitationORM.id)
        )
        return [_to_invitation(row) for row in rows]

    async def add(self, invitation: Invitation) -> None:
        self._session.add(
            WorkspaceInvitationORM(
                id=invitation.id,
                workspace_id=invitation.workspace_id,
                email=invitation.email,
                role=invitation.role,
                token_hash=invitation.token_hash,
                status=invitation.status,
                created_at=invitation.created_at,
                expires_at=invitation.expires_at,
            )
        )
        await self._session.flush()

    async def save(self, invitation: Invitation) -> None:
        row = await self._session.get_one(WorkspaceInvitationORM, invitation.id)
        row.status = invitation.status
        await self._session.flush()

    async def delete_by_email(self, email: str) -> None:
        await self._session.execute(
            delete(WorkspaceInvitationORM)
            .where(func.lower(WorkspaceInvitationORM.email) == email.lower())
            .execution_options(synchronize_session=False)
        )

    async def expire(self, workspace_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(WorkspaceInvitationORM)
            .where(
                WorkspaceInvitationORM.workspace_id == workspace_id,
                WorkspaceInvitationORM.status == InvitationStatus.PENDING,
                WorkspaceInvitationORM.expires_at <= now,
            )
            .values(status=InvitationStatus.EXPIRED)
        )

    async def revoke_pending(self, workspace_id: UUID, email: str | None = None) -> None:
        query = update(WorkspaceInvitationORM).where(
            WorkspaceInvitationORM.workspace_id == workspace_id,
            WorkspaceInvitationORM.status == InvitationStatus.PENDING,
        )
        if email is not None:
            query = query.where(WorkspaceInvitationORM.email == email)
        await self._session.execute(query.values(status=InvitationStatus.REVOKED))

    async def _find(self, *conditions: ColumnElement[bool]) -> Invitation | None:
        row = await self._session.scalar(select(WorkspaceInvitationORM).where(*conditions), execution_options=FRESH)
        return _to_invitation(row) if row else None


def _can_be_accepted(workspace_id: UUID, now: datetime) -> tuple[ColumnElement[bool], ...]:
    return (
        WorkspaceInvitationORM.workspace_id == workspace_id,
        WorkspaceInvitationORM.status == InvitationStatus.PENDING,
        WorkspaceInvitationORM.expires_at > now,
    )


def _to_workspace(row: WorkspaceORM) -> Workspace:
    return Workspace(
        id=row.id,
        kind=WorkspaceKind(row.kind),
        name=row.name,
        owner_user_id=row.owner_user_id,
        created_at=row.created_at,
        retention_days=row.retention_days,
        personal_features_enabled=row.personal_features_enabled,
        status=WorkspaceStatus(row.status),
        closed_at=row.closed_at,
    )


def _to_member(row: WorkspaceMemberORM) -> Member:
    return Member(
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        role=WorkspaceRole(row.role),
        joined_at=row.joined_at,
        status=MemberStatus(row.status),
        left_at=row.left_at,
    )


def _to_invitation(row: WorkspaceInvitationORM) -> Invitation:
    return Invitation(
        id=row.id,
        workspace_id=row.workspace_id,
        email=row.email,
        role=WorkspaceRole(row.role),
        token_hash=row.token_hash,
        created_at=row.created_at,
        expires_at=row.expires_at,
        status=InvitationStatus(row.status),
    )
