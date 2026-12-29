from jwt_handler.exceptions import ExpiredSignatureError, InvalidTokenError

from platform_core.platform.http.errors import ErrorResponse, ErrorTable


class InvalidCredentialsError(Exception):
    """The answer never tells which part of the credentials was wrong."""


class UserBlockedError(Exception):
    def __init__(self, username: str) -> None:
        super().__init__(f"User with username [{username}] is blocked")


class UserNotFoundError(Exception):
    pass


class UserAlreadyExistsError(Exception):
    def __init__(self) -> None:
        super().__init__("Unique constraint violation")


class UserDeletionConflictError(Exception):
    def __init__(self) -> None:
        super().__init__("Account is referenced by retained records; resolve ownership and retention before deletion")


class InvalidLinkError(Exception):
    """The link of an email is wrong, expired or already used."""


class RecoveryLoginRequiredError(Exception):
    def __init__(self) -> None:
        super().__init__("Sign in with a recovery code to replace the authenticator")


class MfaAlreadyConfiguredError(Exception):
    def __init__(self) -> None:
        super().__init__("MFA is already configured")


class MfaNotConfiguredError(Exception):
    def __init__(self) -> None:
        super().__init__("MFA is not configured for this account")


class InvalidMfaCodeError(Exception):
    def __init__(self) -> None:
        super().__init__("Invalid MFA code")


class OAuthNotConfiguredError(Exception):
    pass


class OAuthFailedError(Exception):
    pass


class OAuthUserBlockedError(Exception):
    def __init__(self) -> None:
        super().__init__("User is blocked")


class OAuthAccountNotVerifiedError(Exception):
    def __init__(self) -> None:
        super().__init__("Verify the existing account email before using OAuth")


class ConsentVersionError(Exception):
    """The user has read a version of the document that is not the current one."""


BEARER = {"WWW-Authenticate": "Bearer"}

IDENTITY_ERRORS: ErrorTable = {
    InvalidCredentialsError: ErrorResponse(401, "INVALID_CREDENTIALS", "Invalid password or login", BEARER),
    InvalidTokenError: ErrorResponse(401, "INVALID_TOKEN", headers=BEARER),
    ExpiredSignatureError: ErrorResponse(401, "TOKEN_EXPIRED", headers=BEARER),
    UserBlockedError: ErrorResponse(403, "USER_BLOCKED"),
    UserNotFoundError: ErrorResponse(404, "USER_NOT_FOUND"),
    UserAlreadyExistsError: ErrorResponse(400, "USER_ALREADY_EXISTS"),
    UserDeletionConflictError: ErrorResponse(409, "USER_DELETION_CONFLICT"),
    InvalidLinkError: ErrorResponse(404, "INVALID_LINK"),
    MfaAlreadyConfiguredError: ErrorResponse(409, "MFA_ALREADY_CONFIGURED"),
    RecoveryLoginRequiredError: ErrorResponse(403, "RECOVERY_LOGIN_REQUIRED"),
    MfaNotConfiguredError: ErrorResponse(400, "MFA_NOT_CONFIGURED"),
    InvalidMfaCodeError: ErrorResponse(401, "INVALID_MFA_CODE"),
    OAuthNotConfiguredError: ErrorResponse(501, "OAUTH_NOT_CONFIGURED"),
    OAuthFailedError: ErrorResponse(400, "OAUTH_FAILED"),
    OAuthUserBlockedError: ErrorResponse(403, "USER_BLOCKED"),
    OAuthAccountNotVerifiedError: ErrorResponse(409, "OAUTH_ACCOUNT_NOT_VERIFIED"),
    ConsentVersionError: ErrorResponse(
        409, "CONSENT_VERSION_OUTDATED", "The document has another version. Read and accept it"
    ),
}
