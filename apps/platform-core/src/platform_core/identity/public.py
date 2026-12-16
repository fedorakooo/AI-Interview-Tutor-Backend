"""What the other modules may use from Identity."""

from platform_core.identity.access import CurrentUser, PlatformAdmin
from platform_core.identity.entities import PlatformRole
from platform_core.identity.registration.steps import IRegistrationStep
from platform_core.platform.http.auth import Principal

__all__ = ["CurrentUser", "IRegistrationStep", "PlatformAdmin", "PlatformRole", "Principal"]
