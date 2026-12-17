import logging
from collections.abc import Iterator
from contextlib import contextmanager

import asyncpg
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError

from src.domain.exceptions.dependency_errors import DependencyUnavailableError

logger = logging.getLogger(__name__)

# While a connection is being opened, errors of asyncpg and of the network come without a wrapper of SQLAlchemy.
STORAGE_ERRORS = (SQLAlchemyError, asyncpg.PostgresError, asyncpg.InterfaceError, OSError)


@contextmanager
def storage_errors() -> Iterator[None]:
    try:
        yield
    except STORAGE_ERRORS as exc:
        # The text of a database error can quote the stored data, so only its kind is logged.
        cause = exc.orig if isinstance(exc, DBAPIError) and exc.orig is not None else exc
        logger.warning(
            "PostgreSQL request failed error=%s sqlstate=%s", type(cause).__name__, getattr(cause, "sqlstate", None)
        )
        raise DependencyUnavailableError() from exc


def is_unique_violation(error: IntegrityError) -> bool:
    return getattr(error.orig, "sqlstate", None) == asyncpg.UniqueViolationError.sqlstate
