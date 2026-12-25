import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from uuid import uuid4

from jwt_handler.dtos import TokenInfoDTO

from platform_core.identity.entities import NewUser
from platform_core.identity.errors import (
    OAuthAccountNotVerifiedError,
    OAuthFailedError,
    OAuthNotConfiguredError,
    OAuthUserBlockedError,
)
from platform_core.identity.interfaces import IOAuthStateStore
from platform_core.identity.mfa.use_cases import require_mfa_code
from platform_core.identity.oauth.providers import IOAuthProvider, OAuthProfile
from platform_core.identity.password_hashing import hash_password
from platform_core.identity.profile.inactivity import RecordActivity
from platform_core.identity.registration.steps import IRegistrationStep, create_user
from platform_core.identity.tokens import TokenService
from platform_core.identity.unit_of_work import IdentityUnitOfWork


@dataclass(frozen=True)
class OAuthStart:
    authorization_url: str
    state: str


class StartOAuth:
    def __init__(self, providers: Mapping[str, IOAuthProvider], states: IOAuthStateStore) -> None:
        self._providers = providers
        self._states = states

    async def __call__(self, provider_name: str) -> OAuthStart:
        provider = self._providers.get(provider_name.lower())
        if provider is None:
            raise OAuthNotConfiguredError(
                f"OAuth provider '{provider_name}' is not configured (set provider client id/secret env vars)"
            )
        state = secrets.token_urlsafe(24)
        await self._states.save(state, provider_name.lower())
        return OAuthStart(provider.authorization_url(state), state)


class CompleteOAuth:
    """Signs in with a provider and creates the account at the first visit."""

    def __init__(
        self,
        unit_of_work: Callable[[], IdentityUnitOfWork],
        providers: Mapping[str, IOAuthProvider],
        states: IOAuthStateStore,
        tokens: TokenService,
        record_activity: RecordActivity,
        steps: Sequence[IRegistrationStep] = (),
    ) -> None:
        self._unit_of_work = unit_of_work
        self._providers = providers
        self._states = states
        self._tokens = tokens
        self._record_activity = record_activity
        self._steps = steps

    async def __call__(self, provider_name: str, code: str, state: str, totp_code: str | None = None) -> TokenInfoDTO:
        provider = self._providers.get(provider_name.lower())
        if provider is None:
            raise OAuthNotConfiguredError(f"OAuth provider '{provider_name}' is not configured")
        if await self._states.take(state) != provider_name.lower():
            raise OAuthFailedError("Invalid OAuth state")
        profile = await provider.fetch_profile(code)
        async with self._unit_of_work() as uow:
            user = await uow.users.get_by_email(profile.email)
            if user is None:
                user = await create_user(uow, await _to_new_user(profile), self._steps)
            elif user.is_blocked:
                raise OAuthUserBlockedError()
            elif not user.is_email_verified:
                # Somebody else could have registered this address before its owner.
                raise OAuthAccountNotVerifiedError()
        require_mfa_code(user, totp_code)
        await self._record_activity(user)
        return self._tokens.issue(user)


async def _to_new_user(profile: OAuthProfile) -> NewUser:
    return NewUser(
        first_name=profile.first_name,
        second_name=profile.second_name,
        username=profile.username,
        # The provider gives no phone number, but the column is required and unique.
        phone_number=f"+1000{uuid4().int % 10_000_000:07d}",
        email=profile.email,
        hashed_password=await hash_password(secrets.token_urlsafe(24)),
        is_email_verified=True,
    )
