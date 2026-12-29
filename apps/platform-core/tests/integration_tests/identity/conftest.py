from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from jwt_handler.handlers import JWTTokenHandler
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from platform_core.main import create_app

PASSWORD = "Correct-horse-1"
NEW_PASSWORD = "Changed-horse-2"


def profile(username: str = "robin", **changes: str) -> dict[str, str]:
    digits = "".join(str(ord(letter) % 10) for letter in username).ljust(10, "0")[:10]
    return {
        "first_name": "Robin",
        "second_name": "Иванова",
        "username": username,
        "phone_number": f"+{digits}",
        "email": f"{username}@example.com",
        "password": PASSWORD,
        **changes,
    }


@dataclass
class Session:
    """A signed-in user. It keeps its tokens until ``log_in`` replaces them."""

    client: httpx.AsyncClient
    user_id: UUID
    username: str
    access_token: str = ""
    refresh_token: str = ""

    async def request(
        self, method: str, path: str, *, headers: dict[str, str] | None = None, **options: Any
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.access_token}", **(headers or {})}
        return await self.client.request(method, f"/api/v1{path}", headers=headers, **options)

    async def try_log_in(self, password: str = PASSWORD, **form: str) -> httpx.Response:
        data = {"username": self.username, "password": password, **form}
        return await self.client.post("/api/v1/auth/token", data=data)

    async def log_in(self, password: str = PASSWORD, **form: str) -> None:
        response = await self.try_log_in(password, **form)
        assert response.status_code == 200, response.text
        self.access_token, self.refresh_token = response.json()["access_token"], response.json()["refresh_token"]

    async def refresh(self, refresh_token: str | None = None) -> httpx.Response:
        form = {"refresh_token": refresh_token or self.refresh_token}
        return await self.client.post("/api/v1/auth/refresh", data=form)


@dataclass
class Identity:
    client: httpx.AsyncClient
    engine: AsyncEngine

    async def sign_up(self, username: str = "robin", role: str = "USER", **changes: str) -> Session:
        response = await self.client.post("/api/v1/auth/signup", json=profile(username, **changes))
        assert response.status_code == 201, response.text
        session = Session(self.client, UUID(response.json()["id"]), username)
        await self.set_role(session.user_id, role)
        await session.log_in()
        return session

    async def set_role(self, user_id: UUID, role: str) -> None:
        await self.query("UPDATE users SET role = CAST(:role AS userrole) WHERE id = :id", role=role, id=user_id)

    async def query(self, statement: str, **parameters: Any) -> list[Any]:
        async with self.engine.begin() as connection:
            result = await connection.execute(text(statement), parameters)
            return list(result.all()) if result.returns_rows else []

    async def emails(self) -> list[dict[str, Any]]:
        rows = await self.query(
            "SELECT body FROM outbox_messages WHERE message_type = 'SendEmailRequested' ORDER BY id"
        )
        return [row[0] for row in rows]

    async def last_link_token(self) -> str:
        return str((await self.emails())[-1]["params"]["link"].split("?token=", 1)[1])

    async def audit(self) -> list[Any]:
        return await self.query("SELECT action, actor_user_id, target_id, details FROM audit_records ORDER BY id")


async def clear(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE users, outbox_messages, audit_records, account_deletions, runtime_erasures CASCADE")
        )


@asynccontextmanager
async def running_identity(
    settings: Settings, engine: AsyncEngine, *, raise_app_exceptions: bool = True
) -> AsyncIterator[Identity]:
    """The application without its background tasks, so the emails stay in the outbox."""
    await clear(engine)
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as client:
        yield Identity(client, engine)
    await app.state.container.close()
    await clear(engine)


@pytest_asyncio.fixture
async def identity(settings: Settings, engine: AsyncEngine) -> AsyncIterator[Identity]:
    async with running_identity(settings, engine) as identity:
        yield identity


@pytest.fixture
def token_handler(settings: Settings) -> JWTTokenHandler:
    return JWTTokenHandler(settings.jwt.public_key, settings.jwt.private_key.get_secret_value())
