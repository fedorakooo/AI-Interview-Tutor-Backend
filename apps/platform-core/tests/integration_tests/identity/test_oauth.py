from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from platform_core.config import Settings
from platform_core.identity.oauth import providers
from tests.integration_tests.identity.conftest import Identity

CALLBACK = "/api/v1/auth/oauth/{}/callback"
GOOGLE = {"email": "robin@example.com", "email_verified": True, "name": "Robin Hood", "given_name": "Robin"}
TOKEN = {"access_token": "provider-token"}
OriginalClient = httpx.AsyncClient


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.oauth.google_oauth_client_id = settings.oauth.github_oauth_client_id = "client"
    settings.oauth.google_oauth_client_secret = settings.oauth.github_oauth_client_secret = SecretStr("secret")
    return settings


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Replace the servers of the providers with fixed answers, in the order of the requests."""

    def set_answers(*answers: Any) -> None:
        queue = list(answers)
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=queue.pop(0)))
        monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **options: OriginalClient(transport=transport))

    return set_answers


async def start(identity: Identity, provider: str) -> str:
    response = await identity.client.get(f"/api/v1/auth/oauth/{provider}/start")
    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert query["state"] == [response.json()["state"]]
    assert query["redirect_uri"] == ["http://localhost:3000/oauth/callback"]
    return str(response.json()["state"])


async def finish(identity: Identity, provider: str, **body: str) -> httpx.Response:
    state = await start(identity, provider)
    return await identity.client.post(CALLBACK.format(provider), json={"code": "code", "state": state, **body})


async def test_first_visit_creates_a_verified_account_and_the_next_one_reuses_it(
    identity: Identity, answer: Callable[..., None]
) -> None:
    for _ in range(2):
        answer(TOKEN, GOOGLE)
        response = await finish(identity, "google")
        assert response.status_code == 200
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
        me = (await identity.client.get("/api/v1/user/me/", headers=headers)).json()
        assert (me["username"], me["email"], me["is_email_verified"]) == ("Robin_Hood", "robin@example.com", True)
    assert await identity.query("SELECT count(*) FROM users") == [(1,)]
    assert await identity.query("SELECT kind FROM workspaces") == [("personal",)]
    assert await identity.emails() == []


async def test_state_works_once_and_only_for_its_provider(identity: Identity, answer: Callable[..., None]) -> None:
    answer(TOKEN, GOOGLE)
    state = await start(identity, "google")
    parameters = {"code": "code", "state": state}
    assert (await identity.client.get(CALLBACK.format("google"), params=parameters)).status_code == 200
    other_state = await start(identity, "google")
    for provider, value in (("google", state), ("github", other_state)):
        response = await identity.client.get(CALLBACK.format(provider), params={"code": "code", "state": value})
        assert (response.status_code, response.json()["detail"]) == (400, "Invalid OAuth state")


@pytest.mark.parametrize(
    ("provider", "answers", "detail"),
    [
        ("google", [{"error": "invalid_grant"}], "OAuth token exchange failed"),
        ("google", [TOKEN, {**GOOGLE, "email_verified": False}], "OAuth email is not verified"),
        (
            "github",
            [
                TOKEN,
                {"login": "robin", "email": "robin@example.com"},
                [{"email": "robin@example.com", "primary": True}],
            ],
            "OAuth provider did not return an email",
        ),
    ],
)
async def test_unverified_identity_is_rejected(
    identity: Identity, answer: Callable[..., None], provider: str, answers: list[Any], detail: str
) -> None:
    answer(*answers)
    response = await finish(identity, provider)
    assert (response.status_code, response.json()["detail"]) == (400, detail)
    assert await identity.query("SELECT id FROM users") == []


async def test_existing_account_needs_a_verified_email_no_block_and_the_second_factor(
    identity: Identity, answer: Callable[..., None]
) -> None:
    await identity.sign_up()
    emails = [{"email": "robin@example.com", "primary": True, "verified": True}]
    for change, status, detail in (
        ("is_blocked = false", 409, "Verify the existing account email before using OAuth"),
        ("is_email_verified = true, is_blocked = true", 403, "User is blocked"),
        ("is_blocked = false, mfa_secret = 'JBSWY3DPEHPK3PXP'", 401, "Invalid password or login"),
        ("mfa_secret = NULL", 200, None),
    ):
        await identity.query(f"UPDATE users SET {change}")
        answer(TOKEN, {"login": "other", "email": "untrusted@example.com"}, emails)
        response = await finish(identity, "github")
        assert (response.status_code, response.json().get("detail")) == (status, detail)


async def test_unknown_provider_is_not_implemented(identity: Identity) -> None:
    response = await identity.client.get("/api/v1/auth/oauth/Unknown")
    assert response.status_code == 501
    assert response.json()["detail"].startswith("OAuth provider 'Unknown' is not configured (set")
    response = await identity.client.get(CALLBACK.format("Unknown"), params={"code": "c", "state": "s"})
    assert (response.status_code, response.json()["detail"]) == (501, "OAuth provider 'Unknown' is not configured")
