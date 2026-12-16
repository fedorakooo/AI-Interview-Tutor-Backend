from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from platform_core.identity.consents.documents import CURRENT_VERSIONS
from platform_core.identity.entities import Consent, ConsentKind
from platform_core.identity.errors import ConsentVersionError
from platform_core.identity.repository import ConsentRepository
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class GetConsents:
    """Returns the accepted current version of every document, or nothing for a document that must be shown."""

    def __init__(self, unit_of_work: Callable[[], IdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> dict[ConsentKind, Consent | None]:
        async with self._unit_of_work() as uow:
            return {kind: await uow.consents.get(user_id, kind, version) for kind, version in CURRENT_VERSIONS.items()}


class AcceptConsent:
    def __init__(self, unit_of_work: Callable[[], IdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID, kind: ConsentKind, document_version: str) -> Consent:
        """Only the current text can be accepted. A repeat keeps the moment of the first acceptance."""
        if document_version != CURRENT_VERSIONS[kind]:
            raise ConsentVersionError()
        async with self._unit_of_work() as uow:
            return await uow.consents.add(Consent(user_id, kind, document_version, datetime.now(UTC)))


async def has_current_consent(user_id: UUID, kind: ConsentKind, uow: SqlAlchemyUnitOfWork) -> bool:
    """For the other modules, in the transaction of the caller."""
    return await ConsentRepository(uow.session).get(user_id, kind, CURRENT_VERSIONS[kind]) is not None
