from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class UserDeletedMessage(BaseModel):
    """Task for the service that stores files of a user: delete them, because the account is gone."""

    user_id: UUID
    event: Literal["user_deleted"] = "user_deleted"
