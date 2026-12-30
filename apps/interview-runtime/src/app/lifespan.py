from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI
from src.app.container import build_container
from src.app.storage import create_storage
from src.config import settings
from src.infrastructure.redis.client import create_redis_client


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Close all clients even if both usage stores are unavailable during shutdown.
    async with AsyncExitStack() as stack:
        storage = create_storage(settings)
        stack.push_async_callback(storage.close)
        redis_client = create_redis_client()
        stack.push_async_callback(redis_client.aclose)
        http_client = await stack.enter_async_context(
            httpx.AsyncClient(timeout=settings.platform_core_settings.timeout_seconds)
        )
        container = build_container(storage, redis_client, http_client)
        stack.push_async_callback(container.event_publisher.close)
        container.usage_writer.start()
        stack.push_async_callback(container.usage_writer.stop)
        for task in container.periodic_tasks:
            task.start()
            stack.push_async_callback(task.stop)

        app.state.container = container
        app.state.storage = storage
        app.state.redis_client = redis_client
        yield
