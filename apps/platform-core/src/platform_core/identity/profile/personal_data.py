from typing import Any
from uuid import UUID

from platform_core.identity.errors import UserNotFoundError
from platform_core.identity.repository import ConsentRepository, UserRepository
from platform_core.identity.schemas import UserResponse
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


async def export_account(user_id: UUID, uow: SqlAlchemyUnitOfWork) -> dict[str, Any]:
    """Return the profile and the accepted consents, ready for JSON. The secrets of the account are left out."""
    user = await UserRepository(uow.session).get(user_id)
    if user is None:
        raise UserNotFoundError(f"User with ID {user_id} not found")
    consents = await ConsentRepository(uow.session).find(user_id)
    return {
        "profile": {
            **UserResponse.from_user(user).model_dump(mode="json"),
            "last_active_at": user.last_active_at.isoformat(),
        },
        "consents": [
            {
                "kind": item.kind.value,
                "document_version": item.document_version,
                "accepted_at": item.accepted_at.isoformat(),
            }
            for item in consents
        ],
    }
