from collections.abc import Callable, Sequence

from platform_core.identity.emails import AccountEmails
from platform_core.identity.entities import NewUser, User
from platform_core.identity.password_hashing import hash_password
from platform_core.identity.registration.steps import IRegistrationStep, create_user
from platform_core.identity.unit_of_work import IdentityUnitOfWork


class RegisterUser:
    def __init__(
        self,
        unit_of_work: Callable[[], IdentityUnitOfWork],
        emails: AccountEmails,
        steps: Sequence[IRegistrationStep] = (),
    ) -> None:
        self._unit_of_work = unit_of_work
        self._emails = emails
        self._steps = steps

    async def __call__(
        self, *, first_name: str, second_name: str, username: str, phone_number: str, email: str, password: str
    ) -> User:
        new_user = NewUser(
            first_name=first_name,
            second_name=second_name,
            username=username,
            phone_number=phone_number,
            email=email,
            hashed_password=await hash_password(password),
        )
        async with self._unit_of_work() as uow:
            user = await create_user(uow, new_user, self._steps)
            await self._emails.send_verification(uow.outbox, user)
        return user
