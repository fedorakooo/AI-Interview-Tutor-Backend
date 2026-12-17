from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from src.config import PostgresSettings


def create_engine(settings: PostgresSettings) -> AsyncEngine:
    # The pool connects on the first use.
    return create_async_engine(
        settings.url,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.timeout_seconds,
        pool_pre_ping=True,
        connect_args={"timeout": settings.timeout_seconds, "command_timeout": settings.timeout_seconds},
        # Statement parameters hold the answers of candidates, and database errors end up in the log.
        hide_parameters=True,
    )
