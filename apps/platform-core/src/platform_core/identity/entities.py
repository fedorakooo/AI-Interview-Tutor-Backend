from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

# 24 months with a leap day.
INACTIVE_ACCOUNT_LIFETIME: Final = timedelta(days=731)
INACTIVITY_NOTICE_PERIOD: Final = timedelta(days=30)
# The activity is stored at most this often, so an active person causes no write on every sign-in.
ACTIVITY_PRECISION: Final = timedelta(days=1)


class PlatformRole(StrEnum):
    USER = "USER"
    PLATFORM_ADMIN = "PLATFORM_ADMIN"


class ConsentKind(StrEnum):
    # The CV goes to an external AI provider that extracts its data.
    CV_AI_PROVIDER = "cv_ai_provider"


@dataclass(frozen=True)
class Consent:
    """The user accepted one version of one document."""

    user_id: UUID
    kind: ConsentKind
    document_version: str
    accepted_at: datetime


class DeletionReason(StrEnum):
    REQUESTED = "requested"
    INACTIVE = "inactive"


@dataclass(frozen=True)
class AccountDeletion:
    """A deleted account whose files and interviews are still being erased outside the database."""

    id: UUID
    user_id: UUID
    reason: DeletionReason
    requested_at: datetime


@dataclass(frozen=True)
class NewUser:
    first_name: str
    second_name: str
    username: str
    phone_number: str
    email: str
    hashed_password: str
    is_email_verified: bool = False
    id: UUID = field(default_factory=uuid4)


@dataclass
class User:
    """An account. A change that must end every open session raises ``auth_version``, which the tokens repeat."""

    id: UUID
    first_name: str
    second_name: str
    username: str
    phone_number: str
    email: str
    hashed_password: str
    role: PlatformRole
    is_blocked: bool
    is_email_verified: bool
    mfa_secret: str | None
    auth_version: int
    created_at: datetime
    modified_at: datetime
    last_active_at: datetime
    inactivity_notice_at: datetime | None

    def deletes_at(self, notice_at: datetime) -> datetime:
        """Return when the account ends if nobody signs in. A late notice moves the end too."""
        return max(self.last_active_at + INACTIVE_ACCOUNT_LIFETIME, notice_at + INACTIVITY_NOTICE_PERIOD)

    def set_password(self, hashed_password: str) -> None:
        self.hashed_password = hashed_password
        self.auth_version += 1

    def set_email(self, email: str) -> None:
        if email != self.email:
            self.email = email
            self.is_email_verified = False
            self.auth_version += 1

    def set_blocked(self, is_blocked: bool) -> None:
        if is_blocked != self.is_blocked:
            self.is_blocked = is_blocked
            self.auth_version += 1

    def make_administrator(self) -> bool:
        if self.role == PlatformRole.PLATFORM_ADMIN:
            return False
        self.role = PlatformRole.PLATFORM_ADMIN
        self.auth_version += 1
        return True

    def set_mfa_secret(self, secret: str) -> None:
        self.mfa_secret = secret
        self.auth_version += 1


@dataclass(frozen=True)
class ProfileChanges:
    """New values of the profile. ``None`` keeps the stored value."""

    first_name: str | None = None
    second_name: str | None = None
    phone_number: str | None = None
    email: str | None = None

    def apply(self, user: User) -> None:
        user.first_name = self.first_name or user.first_name
        user.second_name = self.second_name or user.second_name
        user.phone_number = self.phone_number or user.phone_number
        if self.email:
            user.set_email(self.email)


class OrderField(StrEnum):
    DESC = "DESC"
    ASC = "ASC"


class UserSortField(StrEnum):
    FIRST_NAME = "first_name"
    SECOND_NAME = "second_name"
    USERNAME = "username"
    CREATED_AT = "created_at"


@dataclass(frozen=True)
class UserFilter:
    page: int
    limit: int
    sort_by: UserSortField
    order_by: OrderField
    name: str | None = None
