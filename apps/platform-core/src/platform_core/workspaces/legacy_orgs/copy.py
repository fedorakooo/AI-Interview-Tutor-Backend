"""TEMP(step-5.12): repeats the organizations and their members in the tables of the hiring flow."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.legacy_orgs.models import LegacyOrganizationMemberORM, LegacyOrganizationORM

COPY_ORGANIZATION = text(
    """
    INSERT INTO organizations (id, name, owner_user_id, retention_days)
    SELECT id, name, owner_user_id, retention_days FROM workspaces WHERE id = :workspace_id AND kind = 'organization'
    ON CONFLICT (id) DO UPDATE
    SET name = EXCLUDED.name, owner_user_id = EXCLUDED.owner_user_id, retention_days = EXCLUDED.retention_days,
        updated_at = now()
    """
)
# A hiring manager has fewer rights than a recruiter, so an ordinary member with this role keeps it.
COPY_MEMBERS = text(
    """
    INSERT INTO organization_members AS target (organization_id, user_id, role, status)
    SELECT member.workspace_id, member.user_id,
           CASE WHEN member.role <> 'member' THEN 'admin'
                WHEN old.role = 'hiring_manager' THEN old.role
                ELSE 'recruiter' END,
           CASE WHEN workspace.status = 'active' THEN member.status ELSE 'inactive' END
    FROM workspace_members member
    JOIN workspaces workspace ON workspace.id = member.workspace_id AND workspace.kind = 'organization'
    LEFT JOIN organization_members old
        ON old.organization_id = member.workspace_id AND old.user_id = member.user_id
    WHERE member.workspace_id = :workspace_id
    ON CONFLICT (organization_id, user_id) DO UPDATE
    SET role = EXCLUDED.role, status = EXCLUDED.status, updated_at = now()
    WHERE (target.role, target.status) IS DISTINCT FROM (EXCLUDED.role, EXCLUDED.status)
    """
)


class LegacyRole(StrEnum):
    ADMIN = "admin"
    RECRUITER = "recruiter"
    HIRING_MANAGER = "hiring_manager"


@dataclass(frozen=True)
class LegacyOrganization:
    id: UUID
    name: str
    owner_user_id: UUID
    plan: str
    retention_days: int


class LegacyOrganizationCopy:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def refresh(self, workspace_id: UUID) -> None:
        """Every change of an organization ends with this call, in the same transaction."""
        await self._session.execute(COPY_ORGANIZATION, {"workspace_id": workspace_id})
        await self._session.execute(COPY_MEMBERS, {"workspace_id": workspace_id})

    async def delete(self, workspace_id: UUID) -> bool:
        """Return False when a candidate of the hiring flow still refers to the organization."""
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    delete(LegacyOrganizationORM)
                    .where(LegacyOrganizationORM.id == workspace_id)
                    .execution_options(synchronize_session=False)
                )
        except IntegrityError:
            return False
        return True

    async def set_role(self, workspace_id: UUID, user_id: UUID, role: LegacyRole) -> None:
        """The old roles of an ordinary member are more detailed than the new one."""
        await self._session.execute(
            update(LegacyOrganizationMemberORM)
            .where(
                LegacyOrganizationMemberORM.organization_id == workspace_id,
                LegacyOrganizationMemberORM.user_id == user_id,
            )
            .values(role=role)
        )

    async def get_role(self, workspace_id: UUID, user_id: UUID) -> LegacyRole:
        member = LegacyOrganizationMemberORM
        role = await self._session.scalar(
            select(member.role).where(member.organization_id == workspace_id, member.user_id == user_id)
        )
        return LegacyRole(role)

    async def find_by_member(self, user_id: UUID) -> list[LegacyOrganization]:
        """Return the open organizations of an active member, from the newest."""
        rows = await self._session.scalars(
            select(LegacyOrganizationORM)
            .join(LegacyOrganizationMemberORM, LegacyOrganizationMemberORM.organization_id == LegacyOrganizationORM.id)
            .where(LegacyOrganizationMemberORM.user_id == user_id, LegacyOrganizationMemberORM.status == "active")
            .order_by(LegacyOrganizationORM.created_at.desc(), LegacyOrganizationORM.id)
        )
        return [LegacyOrganization(row.id, row.name, row.owner_user_id, row.plan, row.retention_days) for row in rows]


async def copy_organization_plan(workspace_id: UUID, plan: str, uow: SqlAlchemyUnitOfWork) -> None:
    """Billing repeats the plan here. It is the only code that writes this column."""
    await uow.session.execute(
        update(LegacyOrganizationORM).where(LegacyOrganizationORM.id == workspace_id).values(plan=plan)
    )
