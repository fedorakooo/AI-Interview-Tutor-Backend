from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from sqlalchemy import asc, delete, desc, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.identity.entities import (
    AccountDeletion,
    Consent,
    ConsentKind,
    DeletionReason,
    NewUser,
    OrderField,
    PlatformRole,
    User,
    UserFilter,
)
from platform_core.identity.errors import UserAlreadyExistsError, UserDeletionConflictError
from platform_core.identity.interfaces import IAccountDeletionRepository, IConsentRepository, IUserRepository
from platform_core.identity.models import AccountDeletionORM, ConsentORM, RecoveryCodeORM, UserORM

UNIQUE_VIOLATION = "23505"
# foreign_key_violation, and restrict_violation, which PostgreSQL 18 reports for ON DELETE RESTRICT.
REFERENCED_ROW_SQLSTATES = frozenset({"23503", "23001"})
ERASING, COMPLETED = "erasing", "completed"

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
            role=PlatformRole.USER,
        )
        self._session.add(row)
        return await self._flush(row)

    async def save(self, user: User) -> User:
        row = await self._session.get_one(UserORM, user.id)
        for name in EDITABLE_FIELDS:
            setattr(row, name, getattr(user, name))
        row.role = user.role
        return await self._flush(row)

    async def replace_recovery_codes(self, user_id: UUID, digests: list[str]) -> None:
        await self._session.execute(delete(RecoveryCodeORM).where(RecoveryCodeORM.user_id == user_id))
        self._session.add_all(RecoveryCodeORM(user_id=user_id, digest=digest) for digest in digests)

    async def consume_recovery_code(self, user_id: UUID, digest: str) -> bool:
        consumed = await self._session.scalar(
            delete(RecoveryCodeORM)
            .where(RecoveryCodeORM.user_id == user_id, RecoveryCodeORM.digest == digest)
            .returning(RecoveryCodeORM.user_id)
        )
        return consumed is not None

    async def record_activity(self, user_id: UUID, now: datetime) -> None:
        await self._set_activity(user_id, last_active_at=now, inactivity_notice_at=None)

    async def find_inactive(self, last_active_before: datetime, *, after: UUID | None, limit: int) -> list[UUID]:
        query = select(UserORM.id).where(UserORM.last_active_at <= last_active_before, UserORM.is_blocked.is_(False))
        if after is not None:
            query = query.where(UserORM.id > after)
        return list(await self._session.scalars(query.order_by(UserORM.id).limit(limit)))

    async def set_inactivity_notice(self, user_id: UUID, now: datetime) -> None:
        await self._set_activity(user_id, inactivity_notice_at=now)

    async def _set_activity(self, user_id: UUID, **values: datetime | None) -> None:
        # The person has not changed the profile, so its time stays.
        await self._session.execute(
            update(UserORM).where(UserORM.id == user_id).values(modified_at=UserORM.modified_at, **values)
        )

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
        role=row.role,
        created_at=row.created_at,
        modified_at=row.modified_at,
        last_active_at=row.last_active_at,
        inactivity_notice_at=row.inactivity_notice_at,
        **{name: getattr(row, name) for name in EDITABLE_FIELDS},
    )


class ConsentRepository(IConsentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(self, user_id: UUID) -> list[Consent]:
        rows = await self._session.scalars(
            select(ConsentORM).where(ConsentORM.user_id == user_id).order_by(ConsentORM.accepted_at)
        )
        return [Consent(row.user_id, ConsentKind(row.kind), row.document_version, row.accepted_at) for row in rows]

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


class AccountDeletionRepository(IAccountDeletionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, deletion: AccountDeletion) -> None:
        self._session.add(
            AccountDeletionORM(
                id=deletion.id,
                user_id=deletion.user_id,
                reason=deletion.reason,
                status=ERASING,
                requested_at=deletion.requested_at,
            )
        )
        await self._session.flush()

    async def find_unfinished(self, limit: int) -> list[AccountDeletion]:
        rows = await self._session.scalars(
            select(AccountDeletionORM)
            .where(AccountDeletionORM.status == ERASING)
            .order_by(AccountDeletionORM.requested_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return [AccountDeletion(row.id, row.user_id, DeletionReason(row.reason), row.requested_at) for row in rows]

    async def complete(self, deletion_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(AccountDeletionORM)
            .where(AccountDeletionORM.id == deletion_id)
            .values(status=COMPLETED, completed_at=now)
        )
