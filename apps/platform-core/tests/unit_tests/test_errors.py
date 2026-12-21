from collections.abc import AsyncIterator
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from platform_core.platform.http.errors import ErrorResponse, install_error_handlers, merge_error_tables


class SeatLimitError(Exception): ...


class TeamSeatLimitError(SeatLimitError): ...


class LoginError(Exception): ...


class BusyError(Exception):
    def __init__(self) -> None:
        self.busy_with, self.secret = UUID(int=7), "value"


class Credentials(BaseModel):
    email: str
    password: int


ERRORS = {
    SeatLimitError: ErrorResponse(409, "SEAT_LIMIT_REACHED"),
    LoginError: ErrorResponse(401, "INVALID_LOGIN", "Invalid password or login", {"WWW-Authenticate": "Bearer"}),
    BusyError: ErrorResponse(409, "BUSY", "Finish the other one first", fields=("busy_with",)),
}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    install_error_handlers(app, ERRORS)
    failures = {
        "seats": SeatLimitError("No free seats"),
        "team-seats": TeamSeatLimitError("No free seats in the team"),
        "login": LoginError("user robin@example.com does not exist"),
        "busy": BusyError(),
        "forbidden": HTTPException(403, "Insufficient permissions"),
        "nested": HTTPException(400, {"secret": "value"}),
        "bug": RuntimeError("connection to db-1 failed"),
    }

    @app.get("/failures/{name}")
    async def fail(name: str) -> None:
        raise failures[name]

    @app.post("/credentials")
    async def accept(credentials: Credentials) -> None: ...

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as http:
        yield http


@pytest.mark.parametrize(
    ("path", "status", "code", "detail"),
    [
        ("/failures/seats", 409, "SEAT_LIMIT_REACHED", "No free seats"),
        ("/failures/team-seats", 409, "SEAT_LIMIT_REACHED", "No free seats in the team"),
        ("/failures/login", 401, "INVALID_LOGIN", "Invalid password or login"),
        ("/failures/forbidden", 403, "FORBIDDEN", "Insufficient permissions"),
        ("/failures/nested", 400, "BAD_REQUEST", "Bad Request"),
        ("/failures/bug", 500, "INTERNAL_ERROR", "An unexpected error occurred"),
        ("/missing", 404, "NOT_FOUND", "Not Found"),
    ],
)
async def test_every_error_has_one_format(
    client: httpx.AsyncClient, path: str, status: int, code: str, detail: str
) -> None:
    response = await client.get(path)
    assert response.status_code == status
    assert response.json() == {"code": code, "detail": detail, "error_code": code}


async def test_error_headers_are_sent(client: httpx.AsyncClient) -> None:
    assert (await client.get("/failures/login")).headers["WWW-Authenticate"] == "Bearer"


async def test_validation_error_names_the_field_but_not_the_input(client: httpx.AsyncClient) -> None:
    response = await client.post("/credentials", json={"password": "my-secret"})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == body["error_code"] == "VALIDATION_ERROR"
    assert "body.email: Field required" in body["detail"]
    assert "body.password: " in body["detail"]
    assert "my-secret" not in response.text


def test_an_exception_cannot_be_mapped_twice() -> None:
    with pytest.raises(ValueError, match="SeatLimitError"):
        merge_error_tables(ERRORS, {SeatLimitError: ErrorResponse(400, "OTHER")})


async def test_body_shows_only_the_named_fields_of_the_exception(client: httpx.AsyncClient) -> None:
    response = await client.get("/failures/busy")

    assert response.status_code == 409
    assert response.json() == {
        "code": "BUSY",
        "detail": "Finish the other one first",
        "error_code": "BUSY",
        "busy_with": "00000000-0000-0000-0000-000000000007",
    }
