import asyncio
from collections.abc import Awaitable, Callable


def add_delay[**P, T](read: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    async def read_and_wait(*args: P.args, **options: P.kwargs) -> T:
        found = await read(*args, **options)
        await asyncio.sleep(0.05)
        return found

    return read_and_wait
