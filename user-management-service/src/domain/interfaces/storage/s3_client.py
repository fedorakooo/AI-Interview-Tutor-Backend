from abc import ABC, abstractmethod


class IS3Client(ABC):
    @abstractmethod
    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        pass

    @abstractmethod
    async def delete_object(self, key: str) -> None:
        pass

    @abstractmethod
    async def delete_prefix(self, prefix: str) -> None:
        """Delete every object whose key starts with the prefix."""
