import pytest

from platform_core.identity.entities import PlatformRole
from platform_core.identity.legacy_roles import UserRole, to_legacy_role, to_platform_role


@pytest.mark.parametrize(
    ("stored", "role"),
    [
        (UserRole.USER, PlatformRole.USER),
        (UserRole.ADMIN, PlatformRole.PLATFORM_ADMIN),
        (UserRole.MODERATOR, PlatformRole.USER),
    ],
)
def test_stored_role_becomes_a_platform_role(stored: UserRole, role: PlatformRole) -> None:
    assert to_platform_role(stored) == role


def test_platform_admin_is_stored_as_admin() -> None:
    assert [to_legacy_role(role) for role in PlatformRole] == [UserRole.USER, UserRole.ADMIN]
