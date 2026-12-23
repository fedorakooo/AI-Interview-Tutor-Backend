"""Row-level security of the tables with the data of a workspace.

The application role sees the rows of one workspace, and only after ``enter_workspace`` in the same transaction. The
background work of all workspaces connects with its own role, see ``ExtensionContext.service_unit_of_work``.

The functions that return SQL are for migrations, also for those of an extension. Applied migrations call them, so a
change of the rules needs a new function and not an edit here.
"""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

WORKSPACE_SETTING = "app.workspace_id"
SERVICE_ROLE = "core_service"
ISOLATION_POLICY = "workspace_isolation"
SERVICE_POLICY = "service_access"

# After the end of a transaction the setting is an empty string and not NULL.
CURRENT_WORKSPACE = f"CAST(NULLIF(current_setting('{WORKSPACE_SETTING}', true), '') AS uuid)"


async def enter_workspace(workspace_id: UUID, session: AsyncSession) -> None:
    """Open the rows of one workspace until the end of the transaction. The caller has checked the access before.

    The setting never outlives the transaction, so it does not stay in a connection of the pool.
    """
    await session.execute(select(func.set_config(WORKSPACE_SETTING, str(workspace_id), True)))


def isolate_by_workspace(table: str) -> list[str]:
    """Return the SQL that protects a table with the column ``workspace_id``."""
    return _isolate(table, f"workspace_id = {CURRENT_WORKSPACE}")


def isolate_by_parent(table: str, column: str, parent: str) -> list[str]:
    """Return the SQL for a table whose ``column`` refers to the ``id`` of a table that is protected already."""
    return _isolate(table, f"EXISTS (SELECT FROM {parent} parent WHERE parent.id = {table}.{column})")


def remove_isolation(table: str) -> list[str]:
    return [
        f"DROP POLICY IF EXISTS {SERVICE_POLICY} ON {table}",
        f"DROP POLICY IF EXISTS {ISOLATION_POLICY} ON {table}",
        f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
    ]


def _isolate(table: str, condition: str) -> list[str]:
    """Without a role in TO the policy holds for every role, so an unknown one sees nothing either.

    The owner of the tables runs only the migrations, and they need all rows, so row-level security is not forced.
    """
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"CREATE POLICY {ISOLATION_POLICY} ON {table} USING ({condition})",
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{SERVICE_ROLE}') THEN
                CREATE POLICY {SERVICE_POLICY} ON {table} TO {SERVICE_ROLE} USING (true);
            END IF;
        END $$
        """,
    ]
