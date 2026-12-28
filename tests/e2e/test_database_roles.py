import asyncio
import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from api_client import INTERVIEW_URL, ApiClient

APP_SCHEMAS = {
    "core_app": "public",
    "core_service": "public",
    "interview_app": "interview",
    "notification_app": "notification",
}
SCHEMAS = sorted(set(APP_SCHEMAS.values()))
FOREIGN_SCHEMAS = [(role, schema) for role in APP_SCHEMAS for schema in SCHEMAS if schema != APP_SCHEMAS[role]]
ISOLATED_TABLES = {
    "assessment_details",
    "assessment_feedback",
    "assessment_topics",
    "assessments",
    "cv_documents",
    "interview_drafts",
    "interview_sessions",
    "knowledge_profiles",
    "quiz_attempts",
    "quiz_questions",
    "quizzes",
    "skill_evidence",
    "skills",
}


OTHER_APPLICATIONS = ["interview_app", "notification_app"]
# Every table, view and sequence of the schema public and whether the role has any right on it or on one of its columns.
RIGHTS_IN_PUBLIC = """
SELECT relname, CASE relkind
    WHEN 'S' THEN has_sequence_privilege(oid, 'USAGE, SELECT, UPDATE')
    ELSE has_table_privilege(oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN')
        OR has_any_column_privilege(oid, 'SELECT, INSERT, UPDATE, REFERENCES')
    END AS has_rights
FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
"""


def run(role: str, *statements: str) -> list[Any]:
    """Run statements in one connection of the role and return the rows of the last one."""

    async def execute() -> list[Any]:
        connection = await asyncpg.connect(
            host="postgres",
            user=role,
            password=os.environ[f"POSTGRES_{role.upper()}_PASSWORD"],
            database=os.environ["POSTGRES_NAME"],
        )
        try:
            rows: list[Any] = []
            for statement in statements:
                rows = await connection.fetch(statement)
            return rows
        finally:
            await connection.close()

    return asyncio.run(execute())


def denied(role: str, statement: str) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        run(role, statement)


@pytest.fixture
def new_table() -> Iterator[str]:
    """A table that the migrator adds to every schema after the stack has started."""
    name = f"probe_{uuid4().hex}"
    run(
        "migrator",
        *(f"CREATE TABLE {schema}.{name} (id serial PRIMARY KEY, note text)" for schema in SCHEMAS),
    )
    yield name
    run("migrator", *(f"DROP TABLE {schema}.{name}" for schema in SCHEMAS))


def test_migrator_owns_every_migrated_table() -> None:
    tables = run("core_app", "SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'public'")
    assert {"alembic_version", "users"} <= {table["tablename"] for table in tables}
    assert {table["tableowner"] for table in tables} == {"migrator"}
    tables = run("notification_app", "SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'notification'")
    assert {tuple(table) for table in tables} == {("alembic_version", "migrator"), ("deliveries", "migrator")}
    tables = run("interview_app", "SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'interview'")
    assert {"alembic_version", "sessions", "session_events"} <= {table["tablename"] for table in tables}
    assert {table["tableowner"] for table in tables} == {"migrator"}


def test_applications_connect_with_their_own_roles(api: ApiClient) -> None:
    api.sign_up()
    # The readiness check of the interview opens its connection.
    assert api.call("GET", f"{INTERVIEW_URL}/health/ready") == {
        "status": "ready",
        "checks": {"redis": "ok", "postgres": "ok"},
    }
    connections = run(
        "core_app",
        "SELECT usename FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()",
    )
    roles = {connection["usename"] for connection in connections}
    # The worker connects for its first email.
    assert {"core_app", "core_service", "interview_app"} <= roles <= set(APP_SCHEMAS)


@pytest.mark.parametrize("role", OTHER_APPLICATIONS)
def test_other_applications_cannot_read_users(role: str) -> None:
    denied(role, "SELECT * FROM public.users")


@pytest.mark.parametrize("role", OTHER_APPLICATIONS)
def test_other_applications_have_no_rights_in_public(new_table: str, role: str) -> None:
    [schema] = run(role, "SELECT has_schema_privilege('public', 'USAGE'), has_schema_privilege('public', 'CREATE')")
    assert tuple(schema) == (False, False)
    rights = {row["relname"]: row["has_rights"] for row in run(role, RIGHTS_IN_PUBLIC)}
    assert {"users", "credit_ledger", new_table, f"{new_table}_id_seq"} <= rights.keys()
    assert [name for name, has_rights in rights.items() if has_rights] == []


@pytest.mark.parametrize("role", OTHER_APPLICATIONS)
def test_other_applications_cannot_write_to_public(new_table: str, role: str) -> None:
    denied(role, f"INSERT INTO public.{new_table} (note) VALUES ('forbidden')")
    denied(role, "CREATE TABLE public.forbidden (id int)")


@pytest.mark.parametrize(("role", "schema"), FOREIGN_SCHEMAS)
def test_application_cannot_read_a_foreign_schema(new_table: str, role: str, schema: str) -> None:
    denied(role, f"SELECT * FROM {schema}.{new_table}")


@pytest.mark.parametrize(("role", "schema"), APP_SCHEMAS.items())
def test_application_uses_tables_created_later_by_the_migrator(new_table: str, role: str, schema: str) -> None:
    table = f"{schema}.{new_table}"
    rows = run(
        role,
        f"INSERT INTO {table} (note) VALUES ('first'), ('second')",
        f"UPDATE {table} SET note = 'changed' WHERE id = 1",
        f"DELETE FROM {table} WHERE id = 2",
        f"SELECT id, note FROM {table}",
    )
    assert [tuple(row) for row in rows] == [(1, "changed")]


@pytest.mark.parametrize("role", ["core_app", "core_service"])
def test_core_only_reads_and_adds_to_the_credit_ledger(role: str) -> None:
    run(role, "SELECT * FROM public.credit_ledger LIMIT 1")
    for statement in (
        "UPDATE public.credit_ledger SET interviews = 0",
        "DELETE FROM public.credit_ledger",
        "TRUNCATE public.credit_ledger",
    ):
        denied(role, statement)


def test_every_protected_table_has_row_level_security() -> None:
    rows = run(
        "core_app", "SELECT relname FROM pg_class WHERE relrowsecurity AND relnamespace = 'public'::regnamespace"
    )
    assert {row["relname"] for row in rows} == ISOLATED_TABLES


@pytest.mark.parametrize(("role", "schema"), APP_SCHEMAS.items())
def test_application_cannot_change_the_schema(new_table: str, role: str, schema: str) -> None:
    denied(role, f"CREATE TABLE {schema}.forbidden (id int)")
    denied(role, f"ALTER TABLE {schema}.{new_table} DISABLE ROW LEVEL SECURITY")


@pytest.mark.parametrize("role", ["migrator", *APP_SCHEMAS])
def test_role_has_no_administrative_rights(role: str) -> None:
    [attributes] = run(
        role,
        "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb,"
        " EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid) AS is_member"
        " FROM pg_roles r WHERE rolname = current_user",
    )
    assert not any(attributes.values())
