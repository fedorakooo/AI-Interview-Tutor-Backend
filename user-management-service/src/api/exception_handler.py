from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from jwt_handler.exceptions.token_errors import TokenError

from src.domain.exceptions.billing_errors import BillingUnavailableError
from src.domain.exceptions.cv_upload_errors import CVUploadError
from src.domain.exceptions.login_errors import LoginError
from src.domain.exceptions.not_found_error import NotFoundError
from src.domain.exceptions.organization_errors import OrganizationAccessError
from src.domain.exceptions.user_errors import UserBlockedError, UserDeletionConflictError
from src.infrastructure.logger.logger import logger
from src.infrastructure.postgres.exceptions.database_errors import DatabaseError, DatabaseUniqueViolationError


def exception_container(app: FastAPI) -> None:
    @app.exception_handler(UserDeletionConflictError)
    async def user_deletion_conflict_handler(request: Request, exc: UserDeletionConflictError):
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(CVUploadError)
    async def cv_upload_exception_handler(request: Request, exc: CVUploadError):
        return JSONResponse(
            status_code=exc.http_status,
            content={"detail": exc.message, "error_code": exc.error_code},
        )

    @app.exception_handler(BillingUnavailableError)
    async def billing_unavailable_exception_handler(request: Request, exc: BillingUnavailableError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc), "error_code": exc.error_code},
        )

    @app.exception_handler(LoginError)
    async def login_exception_handler(request: Request, exc: LoginError):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Invalid password or login"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(TokenError)
    async def token_exception_handler(request: Request, exc: TokenError):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": str(exc)},
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(UserBlockedError)
    async def user_blocked_exception_handler(request: Request, exc: UserBlockedError):
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    def not_found_exception_handler(request: Request, exc: NotFoundError):
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})

    @app.exception_handler(OrganizationAccessError)
    def organization_access_exception_handler(request: Request, exc: OrganizationAccessError):
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Insufficient permissions"})

    @app.exception_handler(DatabaseUniqueViolationError)
    def database_unique_validation_exception_handler(request: Request, exc: DatabaseUniqueViolationError):
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    @app.exception_handler(DatabaseError)
    def database_error_handler(request: Request, exc: DatabaseError):
        logger.error(f"Database error: {str(exc)}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected error occurred"},
        )

    @app.exception_handler(Exception)
    async def server_exception_handler(request: Request, exc: Exception):
        logger.error(f"Unexpected server error: {str(exc)}", exc_info=True)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected error occurred"},
        )
