from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr

from platform_core.identity.entities import ProfileChanges, User
from platform_core.identity.legacy_roles import UserRole, to_legacy_role
from platform_core.identity.policies import Name, PhoneNumber


class UserResponse(BaseModel):
    id: UUID
    first_name: str
    second_name: str
    username: str
    phone_number: str
    email: EmailStr
    role: UserRole
    is_blocked: bool
    created_at: datetime
    modified_at: datetime
    is_email_verified: bool = False
    subscription_tier: str = "free"

    @classmethod
    def from_user(cls, user: User) -> "UserResponse":
        return cls(
            id=user.id,
            first_name=user.first_name,
            second_name=user.second_name,
            username=user.username,
            phone_number=user.phone_number,
            email=user.email,
            role=to_legacy_role(user.role),
            is_blocked=user.is_blocked,
            created_at=user.created_at,
            modified_at=user.modified_at,
            is_email_verified=user.is_email_verified,
            subscription_tier=user.subscription_tier,
        )


class UserUpdateRequest(BaseModel):
    first_name: Name | None = None
    second_name: Name | None = None
    phone_number: PhoneNumber | None = None
    email: EmailStr | None = None

    def to_changes(self) -> ProfileChanges:
        return ProfileChanges(self.first_name, self.second_name, self.phone_number, self.email)
