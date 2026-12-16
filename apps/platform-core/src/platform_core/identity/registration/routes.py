from fastapi import APIRouter
from pydantic import BaseModel, EmailStr

from platform_core.identity.policies import Name, NewPassword, PhoneNumber, Username
from platform_core.identity.registration.register_user import RegisterUser
from platform_core.identity.schemas import UserResponse


class UserCreateRequest(BaseModel):
    first_name: Name
    second_name: Name
    username: Username
    phone_number: PhoneNumber
    password: NewPassword
    email: EmailStr


def create_registration_router(register_user: RegisterUser) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["Auth"])

    @router.post(
        "/signup",
        response_model=UserResponse,
        status_code=201,
        responses={
            400: {"description": "Unique constraint violation"},
            500: {"description": "Unexpected server error"},
        },
    )
    async def signup(user_create_request: UserCreateRequest) -> UserResponse:
        user = await register_user(
            first_name=user_create_request.first_name,
            second_name=user_create_request.second_name,
            username=user_create_request.username,
            phone_number=user_create_request.phone_number,
            email=user_create_request.email,
            password=user_create_request.password.get_secret_value(),
        )
        return UserResponse.from_user(user)

    return router
