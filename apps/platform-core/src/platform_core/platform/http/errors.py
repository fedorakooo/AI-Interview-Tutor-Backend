import logging
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ErrorResponse:
    """HTTP answer for a domain exception. Without ``detail``, the client sees the exception message.

    ``fields`` names the attributes of the exception that the body shows as strings next to the code.
    """

    status: int
    code: str
    detail: str | None = None
    headers: Mapping[str, str] | None = None
    fields: tuple[str, ...] = ()


ErrorTable = Mapping[type[Exception], ErrorResponse]


def merge_error_tables(*tables: ErrorTable) -> dict[type[Exception], ErrorResponse]:
    """Join the tables of the modules. An exception may be described only once."""
    merged: dict[type[Exception], ErrorResponse] = {}
    for table in tables:
        if repeated := merged.keys() & table.keys():
            raise ValueError(f"Exceptions mapped twice: {sorted(error.__name__ for error in repeated)}")
        merged.update(table)
    return merged


def install_error_handlers(app: FastAPI, errors: ErrorTable) -> None:
    async def handle_domain_error(request: Request, exc: Exception) -> JSONResponse:
        response = next(errors[error_type] for error_type in type(exc).__mro__ if error_type in errors)
        fields = {name: str(getattr(exc, name)) for name in response.fields}
        return _build_error_response(
            response.status, response.code, response.detail or str(exc), response.headers, fields
        )

    for error_type in errors:
        app.add_exception_handler(error_type, handle_domain_error)
    app.add_exception_handler(HTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)


def _build_error_response(
    status: int,
    code: str,
    detail: str,
    headers: Mapping[str, str] | None = None,
    fields: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code, "detail": detail, **(fields or {})},
        headers=headers,
    )


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    status = HTTPStatus(exc.status_code)
    detail = exc.detail if isinstance(exc.detail, str) else status.phrase
    return _build_error_response(status, status.name, detail, exc.headers)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # The rejected input is left out because it can be a password or a token.
    problems = (f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors())
    return _build_error_response(422, "VALIDATION_ERROR", "; ".join(problems))


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unexpected error in %s", request.scope["route"].path if "route" in request.scope else "unknown route")
    return _build_error_response(500, "INTERNAL_ERROR", "An unexpected error occurred")
