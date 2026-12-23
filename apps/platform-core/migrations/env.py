import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from platform_core.assessment.adapters import models as assessment_models  # noqa: F401
from platform_core.billing.adapters import models as billing_models  # noqa: F401
from platform_core.billing.adapters import payment_models as billing_payment_models  # noqa: F401
from platform_core.candidate_profile import models as candidate_profile_models  # noqa: F401
from platform_core.config import ExtensionSettings, PostgresSettings
from platform_core.data_export import models as data_export_models  # noqa: F401

# Importing the ORM modules registers their tables in Base.metadata.
from platform_core.identity import models as identity_models  # noqa: F401
from platform_core.learning import models as learning_models  # noqa: F401
from platform_core.migrate import check_extension_migrations
from platform_core.notifications import models as notifications_models  # noqa: F401
from platform_core.platform.audit import models as audit_models  # noqa: F401
from platform_core.platform.db.base import Base
from platform_core.platform.db.legacy_tables import LEGACY_TABLES
from platform_core.platform.extensions import load_extensions
from platform_core.platform.messaging import models as messaging_models  # noqa: F401
from platform_core.quizzes import models as quizzes_models  # noqa: F401
from platform_core.training.adapters import models as training_models  # noqa: F401
from platform_core.workspaces import models as workspaces_models  # noqa: F401
from platform_core.workspaces.legacy_orgs import models as legacy_organization_models  # noqa: F401

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

# Loading an extension registers its tables too.
check_extension_migrations(context.config, load_extensions(ExtensionSettings().extensions))

# The job connects as the migrator role, which owns the tables.
database_url = PostgresSettings().url
target_metadata = Base.metadata


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Hide the tables of user-management-service from autogenerate, or it would propose to drop them."""
    return type_ != "table" or name not in LEGACY_TABLES


def run_migrations_offline() -> None:
    """Print the SQL instead of running it."""
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        include_name=include_name,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, include_name=include_name)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
