from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import asc, delete, desc, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.identity.entities import Consent, ConsentKind, NewUser, OrderField, User, UserFilter
from platform_core.identity.errors import UserAlreadyExistsError, UserDeletionConflictError
from platform_core.identity.interfaces import IConsentRepository, IUserRepository
from platform_core.identity.legacy_roles import UserRole, to_legacy_role, to_platform_role
from platform_core.identity.models import ConsentORM, UserORM

UNIQUE_VIOLATION = "23505"
# foreign_key_violation, and restrict_violation, which PostgreSQL 18 reports for ON DELETE RESTRICT.
REFERENCED_ROW_SQLSTATES = frozenset({"23503", "23001"})

EDITABLE_FIELDS = (
    "first_name",
    "second_name",
    "phone_number",
    "email",
    "hashed_password",
    "is_blocked",
    "is_email_verified",
    "mfa_secret",
    "auth_version",
)


class UserRepository(IUserRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UUID, *, for_update: bool = False) -> User | None:
        query = select(UserORM).where(UserORM.id == user_id)
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self._session.scalar(query)
        return _to_user(row) if row else None

    async def get_many(self, user_ids: Iterable[UUID]) -> list[User]:
        rows = await self._session.scalars(select(UserORM).where(UserORM.id.in_(list(user_ids))))
        return [_to_user(row) for row in rows]

    async def hold_many(self, user_ids: Iterable[UUID]) -> set[UUID]:
        # FOR KEY SHARE, the lock that a foreign key to the user takes too. The rows are locked in the order of the ids.
        query = select(UserORM.id).where(UserORM.id.in_(list(user_ids))).order_by(UserORM.id)
        return set(await self._session.scalars(query.with_for_update(read=True, key_share=True)))

    async def get_by_username(self, username: str) -> User | None:
        row = await self._session.scalar(select(UserORM).where(UserORM.username == username))
        return _to_user(row) if row else None

    async def get_by_email(self, email: str) -> User | None:
        row = await self._session.scalar(select(UserORM).where(UserORM.email == email))
        return _to_user(row) if row else None

    async def find(self, user_filter: UserFilter) -> tuple[list[User], int]:
        query = select(UserORM)
        if name := user_filter.name:
            query = query.where(or_(UserORM.first_name == name, UserORM.second_name == name, UserORM.username == name))
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        direction = asc if user_filter.order_by == OrderField.ASC else desc
        rows = await self._session.scalars(
            query.order_by(direction(getattr(UserORM, user_filter.sort_by)), UserORM.id)
            .offset((user_filter.page - 1) * user_filter.limit)
            .limit(user_filter.limit)
        )
        return [_to_user(row) for row in rows], total or 0

    async def add(self, user: NewUser) -> User:
        row = UserORM(
            id=user.id,
            first_name=user.first_name,
            second_name=user.second_name,
            username=user.username,
            phone_number=user.phone_number,
            email=user.email,
            hashed_password=user.hashed_password,
            is_email_verified=user.is_email_verified,
            role=UserRole.USER,
        )
        self._session.add(row)
        return await self._flush(row)

    async def save(self, user: User) -> User:
        row = await self._session.get_one(UserORM, user.id)
        for name in EDITABLE_FIELDS:
            setattr(row, name, getattr(user, name))
        row.role = to_legacy_role(user.role)
        return await self._flush(row)

    async def copy_subscription_tier(self, user_id: UUID, tier: str) -> None:
        await self._session.execute(update(UserORM).where(UserORM.id == user_id).values(subscription_tier=tier))

    async def delete(self, user_id: UUID) -> bool:
        try:
            deleted = await self._session.scalar(delete(UserORM).where(UserORM.id == user_id).returning(UserORM.id))
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) in REFERENCED_ROW_SQLSTATES:
                raise UserDeletionConflictError() from None
            raise
        return deleted is not None

    async def _flush(self, row: UserORM) -> User:
        try:
            await self._session.flush()
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) == UNIQUE_VIOLATION:
                # The original error quotes the email or the phone number.
                raise UserAlreadyExistsError() from None
            raise
        await self._session.refresh(row)
        return _to_user(row)


def _to_user(row: UserORM) -> User:
    return User(
        id=row.id,
        username=row.username,
        role=to_platform_role(row.role),
        created_at=row.created_at,
        modified_at=row.modified_at,
        subscription_tier=row.subscription_tier,
        **{name: getattr(row, name) for name in EDITABLE_FIELDS},
    )


class ConsentRepository(IConsentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UUID, kind: ConsentKind, document_version: str) -> Consent | None:
        row = await self._session.get(ConsentORM, (user_id, kind, document_version))
        return Consent(row.user_id, ConsentKind(row.kind), row.document_version, row.accepted_at) if row else None

    async def add(self, consent: Consent) -> Consent:
        await self._session.execute(
            insert(ConsentORM)
            .values(
                user_id=consent.user_id,
                kind=consent.kind,
                document_version=consent.document_version,
                accepted_at=consent.accepted_at,
            )
            .on_conflict_do_nothing()
        )
        return await self.get(consent.user_id, consent.kind, consent.document_version) or consent
