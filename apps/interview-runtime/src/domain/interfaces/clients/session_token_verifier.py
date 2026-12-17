from abc import ABC, abstractmethod
from uuid import UUID


class ISessionTokenVerifier(ABC):
    """Port for verifying the connection token of an interview session."""

    @abstractmethod
    def verify(self, token: str) -> UUID:
        """Return the session id of a valid token or raise when the token is invalid."""
