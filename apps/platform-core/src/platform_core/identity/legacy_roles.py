"""TEMP(step-5.12): the database and the tokens keep the role names that the old service and the frontend read."""

from enum import StrEnum

from platform_core.identity.entities import PlatformRole


class UserRole(StrEnum):
    USER = "USER"
    ADMIN = "ADMIN"
    MODERATOR = "MODERATOR"


def to_platform_role(role: UserRole) -> PlatformRole:
    """The former moderators have no special rights."""
    return PlatformRole.PLATFORM_ADMIN if role == UserRole.ADMIN else PlatformRole.USER


def to_legacy_role(role: PlatformRole) -> UserRole:
    return UserRole.ADMIN if role == PlatformRole.PLATFORM_ADMIN else UserRole.USER
