"""Publishes one batch and kills the process before the messages are marked. The outbox test runs this file."""

import asyncio
import os

from sqlalchemy import event
from sqlalchemy.orm import Session

from platform_core.config import Settings
from platform_core.container import build_container
from platform_core.platform.messaging.dispatcher import OutboxDispatcher

CRASH_EXIT_CODE = 9


async def main() -> None:
    container = build_container(Settings())
    await OutboxDispatcher(container.session_factory, container.broker).dispatch()


if __name__ == "__main__":
    event.listen(Session, "before_commit", lambda session: os._exit(CRASH_EXIT_CODE))
    asyncio.run(main())
