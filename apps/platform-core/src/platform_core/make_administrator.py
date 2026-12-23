"""Makes an account an administrator of the platform. No route can do it, so it needs access to the server.

``python -m platform_core.make_administrator <username>``
"""

import argparse
import asyncio

from platform_core.config import PostgresSettings
from platform_core.identity.administration.use_cases import MakeAdministrator
from platform_core.identity.errors import UserNotFoundError
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.db.engine import create_engine, create_session_factory


async def make_administrator(username: str) -> bool:
    """Return False when the account is an administrator already."""
    engine = create_engine(PostgresSettings())
    try:
        session_factory = create_session_factory(engine)
        return await MakeAdministrator(lambda: IdentityUnitOfWork(session_factory))(username)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m platform_core.make_administrator")
    parser.add_argument("username", help="the username of an existing account")
    username = parser.parse_args().username
    try:
        is_changed = asyncio.run(make_administrator(username))
    except UserNotFoundError:
        parser.exit(1, f"There is no account {username}. Sign up in the web application first.\n")
    print(f"{username} is an administrator now. Sign in again." if is_changed else f"{username} was one already.")


if __name__ == "__main__":
    main()
