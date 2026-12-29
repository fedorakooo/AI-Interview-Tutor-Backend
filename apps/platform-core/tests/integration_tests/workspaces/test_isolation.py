"""Nobody reads the data of a foreign workspace: not through a route, and not with a query that forgot its filter."""

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from platform_core.config import Settings
from platform_core.main import create_app
from platform_core.platform.db.base import Base
from platform_core.platform.db.engine import create_engine, create_service_engine
from platform_core.platform.db.workspace_isolation import enter_workspace
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.request_samples import RequestSamples
from tests.integration_tests.workspaces.conftest import Workspaces

pytestmark = pytest.mark.asyncio

PROTECTED_TABLES = {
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

PERSON = "Belongs to one person and not to a workspace, and is read by the id of the account"
ACCESS = "Is read to decide about the access, before the workspace is open"
MONEY = "Counters, dates and ids of the payment provider, without any content"
UNPROTECTED_TABLES = {
    "account_deletions": "The proof of a deletion: an id that leads to nobody",
    "audit_records": "Ids and codes of actions of the whole platform",
    "consents": PERSON,
    "credit_ledger": MONEY,
    "data_exports": PERSON,
    "interview_packs": MONEY,
    "mfa_recovery_codes": PERSON,
    "notification_preferences": PERSON,
    "paid_subscriptions": MONEY,
    "payment_checkouts": MONEY,
    "payment_customers": MONEY,
    "payment_issues": MONEY,
    "plan_requests": MONEY,
    "quiz_uses": MONEY,
    "runtime_erasures": "Ids of the sessions that a background task erases",
    "source_match_requests": "Ids of the sessions that a background task compares",
    "source_matches": "Ids of the topics of the catalogue, without titles",
    "source_preferences": PERSON,
    "subscriptions": ACCESS,
    "training_draft_attempts": PERSON,
    # The content of an organization, but about no person. Every query of the repository names the workspace.
    "training_template_versions": "The system templates belong to no workspace, and everybody reads them",
    "training_templates": "The system templates belong to no workspace, and everybody reads them",
    "usage_periods": MONEY,
    "usage_reservations": MONEY,
    "workspace_invitations": "The invited person is in no workspace yet and finds the row by the token",
    "workspace_members": ACCESS,
    "workspaces": ACCESS,
}

# The tables that name a workspace or a person, and the tables that refer to one of them.
RELATED_TABLES = """
WITH RECURSIVE related AS (
    SELECT c.oid
    FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
    WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace AND NOT a.attisdropped
        AND a.attname IN ('workspace_id', 'user_id')
    UNION
    SELECT conrelid FROM pg_constraint JOIN related ON confrelid = related.oid WHERE contype = 'f'
)
SELECT relname FROM pg_class JOIN related USING (oid)
"""

ADD_CV = (
    "INSERT INTO cv_documents (id, workspace_id, user_id, correlation_id, object_key, status)"
    " VALUES (gen_random_uuid(), :workspace, :person, gen_random_uuid(), gen_random_uuid()::text, 'pending')"
)
ADD_DRAFT = (
    "INSERT INTO interview_drafts (id, workspace_id, user_id, content, created_at, expires_at)"
    " VALUES (gen_random_uuid(), :workspace, :person, '{}', now(), now())"
)
ADD_SESSION = (
    "INSERT INTO interview_sessions (id, workspace_id, user_id, title, status, idempotency_key, request_hash,"
    " created_at, start_deadline) VALUES (:session, :workspace, :person, 'Python', 'completed', 'key', 'hash',"
    " now(), now())"
)
ADD_ASSESSMENT = (
    "INSERT INTO assessments (id, session_id, workspace_id, user_id, status, due_at, requests, created_at)"
    " VALUES (:assessment, :session, :workspace, :person, 'collecting', now(), 0, now())"
)
ADD_TOPIC = (
    "INSERT INTO assessment_topics (assessment_id, topic_id, position, title, required, weight, verdict)"
    " VALUES (:assessment, 'python', 0, 'Python', true, 100, 'strong')"
)
ADD_DETAILS = "INSERT INTO assessment_details (assessment_id, summary, topics) VALUES (:assessment, '', '[]')"
ADD_FEEDBACK = (
    "INSERT INTO assessment_feedback (id, assessment_id, user_id, comment, created_at)"
    " VALUES (gen_random_uuid(), :assessment, :person, 'Wrong', now())"
)
ADD_PROFILE = (
    "INSERT INTO knowledge_profiles (id, workspace_id, user_id, created_at)"
    " VALUES (:profile, :workspace, :person, now())"
)
ADD_SKILL = "INSERT INTO skills (id, profile_id, key) VALUES (:skill, :profile, 'python')"
ADD_EVIDENCE = (
    "INSERT INTO skill_evidence (session_id, topic_id, skill_id, title, result, is_assisted, source, interview_level,"
    " checked_at, algorithm_version)"
    " VALUES (:session, 'python', :skill, 'Python', 'strong', false, 'generated', 'junior', now(), 'scoring-1')"
)

ADD_QUIZ = (
    "INSERT INTO quizzes (id, workspace_id, user_id, topic_title, level, language, question_count, status, requests,"
    " idempotency_key, request_hash, created_at)"
    " VALUES (:quiz, :workspace, :person, 'Python', 'middle', 'en', 3, 'ready', 1, 'key', 'hash', now())"
)
ADD_QUESTION = (
    "INSERT INTO quiz_questions (id, quiz_id, position, type, prompt, choices, rubric)"
    " VALUES (:question, :quiz, 0, 'flashcard', 'GIL', '[]', '[]')"
)
ADD_ATTEMPT = (
    "INSERT INTO quiz_attempts (id, quiz_id, question_id, status, choice_ids, covered_points, requests,"
    " idempotency_key, request_hash, created_at)"
    " VALUES (gen_random_uuid(), :quiz, :question, 'awaiting_rating', '[]', '[]', 0, 'key', 'hash', now())"
)


async def call_every_route(settings: Settings, session: Session, workspace_id: str) -> dict[str, tuple[int, str]]:
    """Call all routes with ``{workspace_id}`` and return the status and the code of each error."""
    app = create_app(settings)
    openapi = app.openapi()
    # The routes come from the application itself, so a route that the schema hides is not lost.
    routes = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and "{workspace_id}" in route.path
        for method in route.methods
    }
    await app.state.container.close()
    samples = RequestSamples(openapi)
    answers = {}
    for method, path in sorted(routes):
        operation = openapi["paths"][path][method.lower()]
        values = samples.parameters(operation, "path") | {"workspace_id": workspace_id}
        response = await session.client.request(
            method,
            path.format(**values),
            params=samples.parameters(operation, "query"),
            headers=samples.parameters(operation, "header") | {"Authorization": f"Bearer {session.access_token}"},
            **samples.body(operation),
        )
        body = response.json() if response.content else {}
        answers[f"{method} {path}"] = (response.status_code, str(body.get("code")))
    return answers


@pytest.mark.parametrize("kind", ["organization", "personal"])
async def test_a_stranger_finds_nothing_on_any_route_of_a_workspace(
    workspaces: Workspaces, settings: Settings, kind: str
) -> None:
    owner, stranger = await workspaces.person("owner"), await workspaces.person("stranger")
    if kind == "organization":
        workspace_id = await workspaces.organization(owner)
    else:
        own = (await owner.request("GET", "/workspaces")).json()
        workspace_id = next(item["id"] for item in own if item["kind"] == "personal")

    answers = await call_every_route(settings, stranger, workspace_id)

    assert len(answers) > 30
    # Only the platform team may call these, whatever the workspace is.
    platform = {route: answer for route, answer in answers.items() if "/admin/" in route}
    assert {status for status, _ in platform.values()} == {403}
    found = {route: answer for route, answer in answers.items() if route not in platform and answer[0] != 404}
    assert found == {}
    # A foreign workspace looks exactly like one that does not exist.
    assert await call_every_route(settings, stranger, str(uuid4())) == answers


@pytest_asyncio.fixture
async def app_engine(settings: Settings, migrated_database: None) -> AsyncIterator[AsyncEngine]:
    """One connection with the role of the application, so the transactions of a test share it."""
    single = settings.postgres.model_copy(update={"pool_size": 1, "max_overflow": 0})
    engine = create_engine(single)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def two_workspaces(workspaces: Workspaces) -> list[UUID]:
    """Two organizations, and each has one row in every protected table."""
    owner = await workspaces.person("owner")
    ids = [UUID(await workspaces.organization(owner, name)) for name in ("First", "Second")]
    for workspace_id in ids:
        await add_rows(workspaces, workspace_id, owner.user_id)
    return ids


async def add_rows(workspaces: Workspaces, workspace_id: UUID, user_id: UUID) -> None:
    query, owner = workspaces.identity.query, {"workspace": workspace_id, "person": user_id}
    session_id, assessment_id, profile_id, skill_id = uuid4(), uuid4(), uuid4(), uuid4()
    await query(ADD_CV, **owner)
    await query(ADD_DRAFT, **owner)
    await query(ADD_SESSION, session=session_id, **owner)
    await query(ADD_ASSESSMENT, assessment=assessment_id, session=session_id, **owner)
    await query(ADD_TOPIC, assessment=assessment_id)
    await query(ADD_DETAILS, assessment=assessment_id)
    await query(ADD_FEEDBACK, assessment=assessment_id, person=user_id)
    await query(ADD_PROFILE, profile=profile_id, **owner)
    await query(ADD_SKILL, skill=skill_id, profile=profile_id)
    await query(ADD_EVIDENCE, session=session_id, skill=skill_id)
    quiz_id, question_id = uuid4(), uuid4()
    await query(ADD_QUIZ, quiz=quiz_id, **owner)
    await query(ADD_QUESTION, quiz=quiz_id, question=question_id)
    await query(ADD_ATTEMPT, quiz=quiz_id, question=question_id)


async def visible(connection: AsyncConnection) -> dict[str, int]:
    return {
        table: int(await connection.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
        for table in sorted(PROTECTED_TABLES)
    }


async def test_the_application_sees_no_protected_row_without_a_workspace(
    two_workspaces: list[UUID], app_engine: AsyncEngine, engine: AsyncEngine
) -> None:
    async with engine.connect() as connection:
        assert await visible(connection) == dict.fromkeys(PROTECTED_TABLES, 2)
    async with app_engine.connect() as connection:
        assert await visible(connection) == dict.fromkeys(PROTECTED_TABLES, 0)


async def test_two_transactions_of_one_connection_do_not_share_the_workspace(
    two_workspaces: list[UUID], app_engine: AsyncEngine
) -> None:
    processes = set()
    for workspace_id in [*two_workspaces, None]:
        async with AsyncSession(app_engine) as session, session.begin():
            if workspace_id is not None:
                await enter_workspace(workspace_id, session)
            connection = await session.connection()
            processes.add(await session.scalar(text("SELECT pg_backend_pid()")))
            expected = 0 if workspace_id is None else 1
            assert await visible(connection) == dict.fromkeys(PROTECTED_TABLES, expected)
            seen = await session.scalar(text("SELECT workspace_id FROM interview_sessions"))
            assert seen == workspace_id
    assert len(processes) == 1


async def test_a_rolled_back_transaction_leaves_no_workspace_behind(
    two_workspaces: list[UUID], app_engine: AsyncEngine
) -> None:
    async with AsyncSession(app_engine) as session:
        await enter_workspace(two_workspaces[0], session)
        await session.rollback()
        assert await visible(await session.connection()) == dict.fromkeys(PROTECTED_TABLES, 0)


async def test_the_application_cannot_write_into_another_workspace(
    two_workspaces: list[UUID], app_engine: AsyncEngine, workspaces: Workspaces
) -> None:
    [owner] = await workspaces.identity.query("SELECT id FROM users")
    async with AsyncSession(app_engine) as session:
        await enter_workspace(two_workspaces[0], session)
        changed = await session.execute(
            text("UPDATE cv_documents SET original_filename = 'x' WHERE workspace_id = :id"), {"id": two_workspaces[1]}
        )
        assert changed.rowcount == 0  # type: ignore[attr-defined]
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.execute(text(ADD_CV), {"workspace": two_workspaces[1], "person": owner.id})


async def test_the_service_role_sees_all_workspaces(two_workspaces: list[UUID], settings: Settings) -> None:
    engine = create_service_engine(settings.postgres, settings.postgres_service)
    async with engine.connect() as connection:
        assert await visible(connection) == dict.fromkeys(PROTECTED_TABLES, 2)
    await engine.dispose()


async def test_a_parallel_request_does_not_change_the_workspace_of_another(
    two_workspaces: list[UUID], settings: Settings
) -> None:
    engine = create_engine(settings.postgres)

    async def read(workspace_id: UUID) -> None:
        async with AsyncSession(engine) as session:
            await enter_workspace(workspace_id, session)
            await asyncio.sleep(0)
            assert await session.scalar(text("SELECT workspace_id FROM interview_sessions")) == workspace_id

    await asyncio.gather(*(read(workspace_id) for workspace_id in two_workspaces * 10))
    await engine.dispose()


async def test_every_table_with_the_content_of_a_workspace_is_protected(
    migrated_database: None, engine: AsyncEngine
) -> None:
    """A new table of Core that leads to a workspace or a person needs the protection or a reason to go without it."""
    async with engine.connect() as connection:
        related = set(await connection.scalars(text(RELATED_TABLES)))
        protected = set(
            await connection.scalars(
                text("SELECT relname FROM pg_class WHERE relrowsecurity AND relnamespace = 'public'::regnamespace")
            )
        )
    # The tables of an extension are checked in its own repository.
    core = {
        str(mapper.local_table.name)
        for mapper in Base.registry.mappers
        if mapper.class_.__module__.startswith("platform_core.")
    }
    assert protected & core == PROTECTED_TABLES
    assert (related & core) - protected == UNPROTECTED_TABLES.keys()
