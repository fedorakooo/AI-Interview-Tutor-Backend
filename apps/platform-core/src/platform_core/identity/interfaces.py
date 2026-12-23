from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from platform_core.identity.entities import AccountDeletion, Consent, ConsentKind, NewUser, User, UserFilter
from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.interfaces import IUnitOfWork
from platform_core.platform.messaging.interfaces import IOutbox


class IUserRepository(ABC):
    @abstractmethod
    async def get(self, user_id: UUID, *, for_update: bool = False) -> User | None: ...

    @abstractmethod
    async def get_many(self, user_ids: Iterable[UUID]) -> list[User]: ...

    @abstractmethod
    async def hold_many(self, user_ids: Iterable[UUID]) -> set[UUID]:
        """Keep these users from a deletion until the end of the transaction. Return the ids that exist."""

    @abstractmethod
    async def get_by_username(self, username: str) -> User | None: ...

    @abstractmethod
    async def get_by_email(self, email: str) -> User | None: ...

    @abstractmethod
    async def find(self, user_filter: UserFilter) -> tuple[list[User], int]:
        """Return one page and the number of all matching users."""

    @abstractmethod
    async def add(self, user: NewUser) -> User: ...

    @abstractmethod
    async def save(self, user: User) -> User: ...

    @abstractmethod
    async def copy_subscription_tier(self, user_id: UUID, tier: str) -> None:
        """TEMP(step-5.12): ``save`` leaves the tier alone, because the subscription belongs to Billing."""

    @abstractmethod
    async def record_activity(self, user_id: UUID, now: datetime) -> None:
        """Take the notice about the deletion back too."""

    @abstractmethod
    async def find_inactive(self, last_active_before: datetime, *, after: UUID | None, limit: int) -> list[UUID]:
        """Return the ids in their order, without the blocked accounts."""

    @abstractmethod
    async def set_inactivity_notice(self, user_id: UUID, now: datetime) -> None: ...

    @abstractmethod
    async def delete(self, user_id: UUID) -> bool: ...


class IConsentRepository(ABC):
    @abstractmethod
    async def find(self, user_id: UUID) -> list[Consent]:
        """Return every accepted version, the oldest first."""

    @abstractmethod
    async def get(self, user_id: UUID, kind: ConsentKind, document_version: str) -> Consent | None: ...

    @abstractmethod
    async def add(self, consent: Consent) -> Consent:
        """Return the stored consent, which is the older one if the version was accepted before."""


class IAccountDeletionRepository(ABC):
    @abstractmethod
    async def add(self, deletion: AccountDeletion) -> None: ...

    @abstractmethod
    async def find_unfinished(self, limit: int) -> list[AccountDeletion]:
        """Lock the oldest ones and skip those that another process has locked."""

    @abstractmethod
    async def complete(self, deletion_id: UUID, now: datetime) -> None: ...


class IIdentityUnitOfWork(IUnitOfWork):
    @property
    @abstractmethod
    def users(self) -> IUserRepository: ...

    @property
    @abstractmethod
    def consents(self) -> IConsentRepository: ...

    @property
    @abstractmethod
    def deletions(self) -> IAccountDeletionRepository: ...

    @property
    @abstractmethod
    def outbox(self) -> IOutbox: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...


class IRefreshTokenStore(ABC):
    """Remembers the refresh tokens that were used or revoked until they expire."""

    @abstractmethod
    async def is_revoked(self, token: str) -> bool: ...

    @abstractmethod
    async def revoke(self, token: str, ttl_seconds: int) -> bool:
        """Return False if the token was revoked before."""


class IOAuthStateStore(ABC):
    @abstractmethod
    async def save(self, state: str, provider: str) -> None: ...

    @abstractmethod
    async def take(self, state: str) -> str | None:
        """Return the provider and forget the state, so it works only once."""
