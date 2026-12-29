from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from jwt_handler.handlers import JWTTokenHandler
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.identity.administration.routes import create_administration_router
from platform_core.identity.administration.use_cases import FindUsers, GetUser, UpdateUser
from platform_core.identity.authenticator import Authenticator
from platform_core.identity.consents.routes import create_consents_router
from platform_core.identity.consents.use_cases import AcceptConsent, GetConsents
from platform_core.identity.email_verification.routes import create_email_verification_router
from platform_core.identity.email_verification.use_cases import RequestEmailVerification, VerifyEmail
from platform_core.identity.emails import AccountEmails
from platform_core.identity.errors import IDENTITY_ERRORS
from platform_core.identity.mfa.routes import create_mfa_router
from platform_core.identity.mfa.use_cases import RotateRecoveryCodes, SetUpMfa, VerifyMfa
from platform_core.identity.oauth.providers import create_providers
from platform_core.identity.oauth.routes import create_oauth_router
from platform_core.identity.oauth.use_cases import CompleteOAuth, StartOAuth
from platform_core.identity.passwords.routes import create_passwords_router
from platform_core.identity.passwords.use_cases import ChangePassword, RequestPasswordReset, ResetPassword
from platform_core.identity.profile.deletion import DeleteAccount, FinishAccountDeletions
from platform_core.identity.profile.inactivity import DeleteInactiveAccounts, RecordActivity
from platform_core.identity.profile.routes import create_profile_router
from platform_core.identity.profile.steps import IAccountDeletionStep
from platform_core.identity.profile.use_cases import GetProfile, UpdateProfile
from platform_core.identity.redis_stores import RedisOAuthStateStore, RedisPendingMfaStore, RedisRefreshTokenStore
from platform_core.identity.registration.register_user import RegisterUser
from platform_core.identity.registration.routes import create_registration_router
from platform_core.identity.registration.steps import IRegistrationStep
from platform_core.identity.sessions.routes import create_sessions_router
from platform_core.identity.sessions.use_cases import LogIn, LogOut, RefreshSession
from platform_core.identity.tokens import TokenService
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.auth import IAuthenticator
from platform_core.platform.http.errors import ErrorTable


@dataclass(frozen=True)
class IdentityModule:
    authenticator: IAuthenticator
    router: APIRouter
    errors: ErrorTable
    background_tasks: Sequence[BackgroundTask]


def build_identity(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
    redis: Redis,
    registration_steps: Sequence[IRegistrationStep] = (),
    deletion_steps: Sequence[IAccountDeletionStep] = (),
    clock: Clock = utc_now,
) -> IdentityModule:
    """An account has data in several workspaces, so its deletion uses ``service_session_factory``."""

    def unit_of_work() -> IdentityUnitOfWork:
        return IdentityUnitOfWork(session_factory)

    def service_unit_of_work() -> IdentityUnitOfWork:
        return IdentityUnitOfWork(service_session_factory)

    tokens = TokenService(
        JWTTokenHandler(public_key=settings.jwt.public_key, private_key=settings.jwt.private_key.get_secret_value())
    )
    emails = AccountEmails(tokens, settings.frontend, settings.rabbitmq)
    refresh_tokens = RedisRefreshTokenStore(redis)
    pending_mfa = RedisPendingMfaStore(redis)
    oauth_states = RedisOAuthStateStore(redis)
    oauth_providers = create_providers(settings.oauth, settings.frontend.oauth_callback_url)

    record_activity = RecordActivity(unit_of_work, clock)
    delete_account = DeleteAccount(service_unit_of_work, deletion_steps, clock)

    router = APIRouter(prefix="/api/v1")
    for item in (
        create_registration_router(RegisterUser(unit_of_work, emails, registration_steps)),
        create_sessions_router(
            LogIn(unit_of_work, tokens, record_activity, pending_mfa),
            RefreshSession(unit_of_work, tokens, refresh_tokens, record_activity),
            LogOut(tokens, refresh_tokens),
        ),
        create_passwords_router(
            RequestPasswordReset(unit_of_work, emails),
            ResetPassword(unit_of_work, tokens),
            ChangePassword(unit_of_work),
        ),
        create_email_verification_router(
            RequestEmailVerification(unit_of_work, emails), VerifyEmail(unit_of_work, tokens)
        ),
        create_mfa_router(
            SetUpMfa(unit_of_work, pending_mfa),
            VerifyMfa(unit_of_work, pending_mfa),
            RotateRecoveryCodes(unit_of_work, pending_mfa),
        ),
        create_oauth_router(
            StartOAuth(oauth_providers, oauth_states),
            CompleteOAuth(unit_of_work, oauth_providers, oauth_states, tokens, record_activity, registration_steps),
        ),
        # The profile comes first: "/user/me/" must not be read as "/user/{user_id}".
        create_profile_router(
            GetProfile(unit_of_work),
            UpdateProfile(unit_of_work),
            delete_account,
        ),
        create_consents_router(GetConsents(unit_of_work), AcceptConsent(unit_of_work)),
        create_administration_router(GetUser(unit_of_work), FindUsers(unit_of_work), UpdateUser(unit_of_work)),
    ):
        router.include_router(item)
    return IdentityModule(
        authenticator=Authenticator(unit_of_work, tokens),
        router=router,
        errors=IDENTITY_ERRORS,
        background_tasks=(
            BackgroundTask(
                "account deletions",
                FinishAccountDeletions(service_unit_of_work, deletion_steps, clock),
                interval_seconds=30,
            ),
            BackgroundTask(
                "inactive accounts",
                DeleteInactiveAccounts(service_unit_of_work, delete_account, emails, clock),
                interval_seconds=3600,
            ),
        ),
    )
