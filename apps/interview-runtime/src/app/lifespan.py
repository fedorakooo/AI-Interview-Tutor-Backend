from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from src.app.container import build_container
from src.app.storage import create_storage
from src.config import settings
from src.infrastructure.redis.client import create_redis_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage = create_storage(settings)
    redis_client = create_redis_client()

    async with httpx.AsyncClient(timeout=settings.user_management_settings.timeout_seconds) as http_client:
        container = build_container(storage, redis_client, http_client)
        await container.completion_dispatcher.start()
        container.usage_writer.start()
        for task in container.periodic_tasks:
            task.start()

        app.state.container = container
        app.state.storage = storage
        app.state.redis_client = redis_client
        try:
            yield
        finally:
            for task in container.periodic_tasks:
                await task.stop()
            await container.completion_dispatcher.stop()
            # The events that are stored here are published by another instance or after the next start.
            await container.usage_writer.stop()
            await container.event_publisher.close()
            await container.completed_publisher.close()
    await redis_client.aclose()
    await storage.close()
