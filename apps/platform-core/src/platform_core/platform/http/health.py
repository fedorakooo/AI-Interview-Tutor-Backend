import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel

logger = logging.getLogger(__name__)

ReadinessCheck = Callable[[], Awaitable[object]]


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "unavailable"]]


def create_health_router(checks: Mapping[str, ReadinessCheck], timeout_seconds: float) -> APIRouter:
    router = APIRouter(tags=["health"])

    async def passes(name: str, check: ReadinessCheck) -> bool:
        try:
            async with asyncio.timeout(timeout_seconds):
                await check()
        except Exception as exc:
            logger.warning("Readiness check failed: %s, %s", name, type(exc).__name__)
            return False
        return True

    @router.get("/health")
    async def health() -> Health:
        """The process answers. Dependencies are not checked."""
        return Health()

    @router.get("/health/ready", responses={503: {"model": Readiness}})
    async def ready(response: Response) -> Readiness:
        """Every dependency answers."""
        results = await asyncio.gather(*(passes(name, check) for name, check in checks.items()))
        if not all(results):
            response.status_code = 503
        return Readiness(
            status="ok" if all(results) else "unavailable",
            checks={name: "ok" if result else "unavailable" for name, result in zip(checks, results, strict=True)},
        )

    return router
