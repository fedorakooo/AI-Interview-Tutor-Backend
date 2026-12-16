import hmac
from typing import Annotated, Any

from fastapi import Depends, Header, HTTPException
from pydantic import SecretStr


class InternalServiceGuard:
    """Lets only the other services of the platform in. Without a configured token nobody passes.

    The token comes in a header and never in the address, because proxies and logs keep addresses.
    """

    def __init__(self, token: SecretStr) -> None:
        self._token = token.get_secret_value().encode()

    @property
    def dependency(self) -> Any:
        return Depends(self._check)

    async def _check(self, token: Annotated[str | None, Header(alias="X-Internal-Service-Token")] = None) -> None:
        if not self._token or token is None or not hmac.compare_digest(token.encode(), self._token):
            raise HTTPException(401, "Invalid internal credentials")
