import asyncio

import bcrypt

from platform_core.identity.policies import BCRYPT_MAX_BYTES


async def hash_password(password: str) -> str:
    if len(password.encode()) > BCRYPT_MAX_BYTES:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    # bcrypt is slow on purpose, so it runs outside the event loop.
    return (await asyncio.to_thread(bcrypt.hashpw, password.encode(), bcrypt.gensalt())).decode()


async def is_password_correct(password: str, hashed_password: str) -> bool:
    if len(password.encode()) > BCRYPT_MAX_BYTES:
        return False
    return await asyncio.to_thread(bcrypt.checkpw, password.encode(), hashed_password.encode())
