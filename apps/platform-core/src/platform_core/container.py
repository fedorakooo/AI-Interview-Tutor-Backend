from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.platform.db.engine import create_engine, create_session_factory
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.http.health import ReadinessCheck
from platform_core.platform.messaging.broker import BrokerConnection


@dataclass(frozen=True)
class Container:
    """Dependencies of one process, wired by hand. Nothing connects before the first use."""

    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    broker: BrokerConnection

    def unit_of_work(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self.session_factory)

    def readiness_checks(self) -> dict[str, ReadinessCheck]:
        return {"postgres": self._check_postgres, "redis": self._check_redis, "rabbitmq": self.broker.check}

    async def close(self) -> None:
        await self.broker.close()
        await self.redis.aclose()
        await self.engine.dispose()

    async def _check_postgres(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def _check_redis(self) -> None:
        await self.redis.ping()


def build_container(settings: Settings) -> Container:
    engine = create_engine(settings.postgres)
    return Container(
        settings=settings,
        engine=engine,
        session_factory=create_session_factory(engine),
        redis=Redis(
            host=settings.redis.host,
            port=settings.redis.port,
            username=settings.redis.user,
            password=settings.redis.password.get_secret_value(),
            decode_responses=True,
        ),
        broker=BrokerConnection(settings.rabbitmq),
    )
