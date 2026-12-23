from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from platform_core.config import PostgresServiceSettings, PostgresSettings


def create_engine(settings: PostgresSettings) -> AsyncEngine:
    """Create the engine of the requests. Its role sees only the workspace that the transaction has entered."""
    return _create(settings.url, settings.pool_size, settings.max_overflow)


def create_service_engine(settings: PostgresSettings, service: PostgresServiceSettings) -> AsyncEngine:
    """Create the engine of the work that belongs to no single workspace. Its role sees the rows of all of them."""
    return _create(settings.url_for(service.user, service.password), service.pool_size, service.max_overflow)


def _create(url: URL, pool_size: int, max_overflow: int) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
        # Statement parameters can hold personal data, and database errors end up in the log.
        hide_parameters=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
