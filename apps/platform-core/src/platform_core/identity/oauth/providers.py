from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import SecretStr

from platform_core.config import OAuthSettings
from platform_core.identity.errors import OAuthFailedError


@dataclass(frozen=True)
class OAuthProfile:
    """The email is verified by the provider."""

    email: str
    username: str
    first_name: str
    second_name: str


class IOAuthProvider(ABC):
    @abstractmethod
    def authorization_url(self, state: str) -> str: ...

    @abstractmethod
    async def fetch_profile(self, code: str) -> OAuthProfile:
        """Exchange the code of the provider for the profile of the user."""


def create_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20.0)


class OAuthProvider(IOAuthProvider):
    auth_url: str
    token_url: str
    profile_url: str
    scope: str

    def __init__(
        self,
        client_id: str,
        client_secret: SecretStr,
        redirect_uri: str,
        http_client: Callable[[], httpx.AsyncClient] = create_http_client,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._http_client = http_client

    def authorization_url(self, state: str) -> str:
        parameters = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": self.scope,
            "state": state,
        }
        return f"{self.auth_url}?{urlencode(parameters)}"

    async def fetch_profile(self, code: str) -> OAuthProfile:
        async with self._http_client() as client:
            headers = {"Authorization": f"Bearer {await self._get_token(client, code)}", "Accept": "application/json"}
            response = await client.get(self.profile_url, headers=headers)
            if response.is_error:
                raise OAuthFailedError("Failed to fetch OAuth profile")
            profile: dict[str, Any] = response.json()
            email = await self._get_email(client, headers, profile)
        if not email:
            raise OAuthFailedError("OAuth provider did not return an email")
        username = profile.get("login") or profile.get("name") or email.split("@")[0]
        return OAuthProfile(
            email=email,
            username=str(username).replace(" ", "_")[:32],
            first_name=str(profile.get("given_name") or profile.get("name") or "OAuth"),
            second_name=str(profile.get("family_name") or "User"),
        )

    async def _get_token(self, client: httpx.AsyncClient, code: str) -> str:
        response = await client.post(
            self.token_url,
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret.get_secret_value(),
                "code": code,
                "redirect_uri": self._redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
        token = None if response.is_error else response.json().get("access_token")
        if not token:
            raise OAuthFailedError("OAuth token exchange failed")
        return str(token)

    @abstractmethod
    async def _get_email(
        self, client: httpx.AsyncClient, headers: dict[str, str], profile: dict[str, Any]
    ) -> str | None:
        """Return the address only if the provider has verified it."""


class GoogleProvider(OAuthProvider):
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    profile_url = "https://www.googleapis.com/oauth2/v3/userinfo"
    scope = "openid email profile"

    async def _get_email(
        self, client: httpx.AsyncClient, headers: dict[str, str], profile: dict[str, Any]
    ) -> str | None:
        if profile.get("email_verified") is not True:
            raise OAuthFailedError("OAuth email is not verified")
        return profile.get("email")


class GitHubProvider(OAuthProvider):
    auth_url = "https://github.com/login/oauth/authorize"
    token_url = "https://github.com/login/oauth/access_token"
    profile_url = "https://api.github.com/user"
    emails_url = "https://api.github.com/user/emails"
    scope = "read:user user:email"

    async def _get_email(
        self, client: httpx.AsyncClient, headers: dict[str, str], profile: dict[str, Any]
    ) -> str | None:
        # The address in the public profile is not verified.
        response = await client.get(self.emails_url, headers=headers)
        if response.is_error:
            return None
        return next((item["email"] for item in response.json() if item.get("primary") and item.get("verified")), None)


def create_providers(settings: OAuthSettings, redirect_uri: str) -> dict[str, IOAuthProvider]:
    """Return only the providers that have credentials."""
    candidates = {
        "google": (GoogleProvider, settings.google_oauth_client_id, settings.google_oauth_client_secret),
        "github": (GitHubProvider, settings.github_oauth_client_id, settings.github_oauth_client_secret),
    }
    return {
        name: provider(client_id, secret, redirect_uri)
        for name, (provider, client_id, secret) in candidates.items()
        if client_id.strip() and secret.get_secret_value().strip()
    }
