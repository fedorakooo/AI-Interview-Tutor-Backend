import asyncio

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Row, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from platform_core.config import PostgresSettings, Settings
from platform_core.main import create_app
from platform_core.platform.db.base import Base
from tests.integration_tests.conftest import SERVICE_ROLE, empty_database, execute

# The last revision that user-management-service applied itself.
LAST_USER_MANAGEMENT_REVISION = "6df8a9b0c1d2"
BEFORE_WORKSPACES, WORKSPACES, SUBSCRIPTIONS = "a1c2e3f4a5b6", "b4d6f8a0c2e4", "c5e7a9b1d3f6"
BEFORE_CV_DOCUMENTS = SUBSCRIPTIONS
BEFORE_OUTBOX_EXPIRY = "e1a3c5d7f9b2"
BEFORE_RETENTION = "a4c6e8f0b2d5"
BEFORE_REMOVAL, REMOVAL = "c8e0a2b4d6f7", "d0f2a4b6c8e1"
BEFORE_USAGE, USAGE = "a7c9e1b3d5f8", "b8d0f2a4c6e9"
BEFORE_PAYMENTS, PAYMENTS, PACKS = "f4b6d8a0c2e5", "d9f1b3c5e7a8", "e2a4c6d8f0b3"
BEFORE_QUIZZES, QUIZZES = "f1c4e6a8b3d9", "b7d2f4a6c8e1"
BEFORE_CV_JOB_ERASURE = QUIZZES
HISTORY = [
    "0167f6ba46f8",
    "a1b2c3d4e5f6",
    "b2c3d4e5f6a7",
    "c3d4e5f6a7b8",
    "d4e5f6a7b8c9",
    "e5f6a7b8c9d0",
    "f6a7b8c9d0e1",
    "07a8b9c0d1e2",
    "18b9c0d1e2f3",
    "29c0d1e2f3a4",
    "3ac7e1b9d2f4",
    "4bd6e7f8a9b0",
    "5ce7f8a9b0c1",
    LAST_USER_MANAGEMENT_REVISION,
]


def query(statement: str) -> list[Row]:
    async def run() -> list[Row]:
        engine = create_async_engine(PostgresSettings().url)
        try:
            async with engine.connect() as connection:
                return list((await connection.execute(text(statement))).all())
        finally:
            await engine.dispose()

    return asyncio.run(run())


def schema() -> list[Row]:
    """Everything that a repeated upgrade could change, including the creation order of the objects."""
    return query(
        "SELECT c.oid, c.relname, a.attname, a.atttypid, a.attnotnull, v.version_num"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"
        " JOIN pg_attribute a ON a.attrelid = c.oid CROSS JOIN alembic_version v"
        " ORDER BY c.oid, a.attnum"
    )


def start_and_check_readiness() -> None:
    async def run() -> None:
        app = create_app(Settings())
        async with app.router.lifespan_context(app):
            await app.state.container.readiness_checks()["postgres"]()

    asyncio.run(run())


@pytest.fixture
def clean_database(migrated_database: None, alembic_config: Config):
    empty_database()
    yield
    empty_database()
    command.upgrade(alembic_config, "head")


def test_history_is_complete_and_has_one_head(alembic_config: Config) -> None:
    script = ScriptDirectory.from_config(alembic_config)
    revisions = [revision.revision for revision in script.walk_revisions()][::-1]
    assert revisions[: len(HISTORY)] == HISTORY
    assert script.get_heads() == [revisions[-1]]


def test_migration_needs_the_service_role(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "a4c6e8f0b2d5")
    asyncio.run(execute(f"ALTER ROLE {SERVICE_ROLE} RENAME TO {SERVICE_ROLE}_hidden"))
    try:
        with pytest.raises(DBAPIError, match="add-core-service-role.sh"):
            command.upgrade(alembic_config, "c8e0a2b4d6f7")
    finally:
        asyncio.run(execute(f"ALTER ROLE {SERVICE_ROLE}_hidden RENAME TO {SERVICE_ROLE}"))


def test_core_starts_on_an_empty_database(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    start_and_check_readiness()


def test_core_starts_on_a_database_that_user_management_migrated(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, LAST_USER_MANAGEMENT_REVISION)
    asyncio.run(
        execute(
            "INSERT INTO users (id, first_name, second_name, username, hashed_password, phone_number, email, role,"
            " is_blocked) VALUES (gen_random_uuid(), 'Robin', 'Sample', 'robin', 'hash', '1', 'robin@example.com',"
            " (enum_range(NULL::userrole))[1], false)"
        )
    )
    command.upgrade(alembic_config, "head")
    assert query("SELECT username FROM users") == [("robin",)]
    start_and_check_readiness()


def test_moderators_become_ordinary_users(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "90b1d2e3f4a5")
    asyncio.run(
        execute(
            *(
                "INSERT INTO users (id, first_name, second_name, username, hashed_password, phone_number, email, role,"
                f" is_blocked) VALUES (gen_random_uuid(), 'Robin', 'Sample', '{role}', 'hash', '{role}', '{role}',"
                f" '{role}', false)"
                for role in ("USER", "ADMIN", "MODERATOR")
            )
        )
    )
    command.upgrade(alembic_config, "head")
    roles = query("SELECT username, role::text FROM users ORDER BY username")
    assert roles == [("ADMIN", "PLATFORM_ADMIN"), ("MODERATOR", "USER"), ("USER", "USER")]


def insert_user(user_id: str, name: str) -> str:
    return (
        "INSERT INTO users (id, first_name, second_name, username, hashed_password, phone_number, email, role,"
        f" is_blocked) VALUES ('{user_id}', 'Robin', 'Sample', '{name}', 'hash', '{name}', '{name}@example.com',"
        " 'USER', false)"
    )


def insert_organization(organization_id: str, name: str, owner: str) -> str:
    return (
        "INSERT INTO organizations (id, name, owner_user_id, plan, retention_days)"
        f" VALUES ('{organization_id}', '{name}', '{owner}', 'team', 90)"
    )


def insert_member(organization_id: str, user_id: str, role: str, status: str = "active") -> str:
    return (
        "INSERT INTO organization_members (organization_id, user_id, role, status)"
        f" VALUES ('{organization_id}', '{user_id}', '{role}', '{status}')"
    )


def rows_as_text(statement: str) -> list[tuple[str, ...]]:
    return [tuple(map(str, row)) for row in query(statement)]


ALICE, BORIS, CLARA, DENIS = (f"00000000-0000-4000-8000-00000000000{number}" for number in range(1, 5))
ACME, OLD_OWNER, CLOSED = (f"00000000-0000-4000-8000-0000000000a{number}" for number in range(1, 4))
WORKSPACES_WITH_MEMBERS = (
    "SELECT w.id, w.kind, w.name, w.owner_user_id, w.retention_days, w.status, m.user_id, m.role, m.status,"
    " m.left_at IS NULL FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id"
    " ORDER BY w.kind, w.id, m.user_id"
)
LEGACY_MEMBERS = "SELECT organization_id, user_id, role, status FROM organization_members ORDER BY 1, 2"


def test_users_and_organizations_become_workspaces(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    users = ((ALICE, "alice"), (BORIS, "boris"), (CLARA, "clara"), (DENIS, "denis"))
    asyncio.run(
        execute(
            *(insert_user(*user) for user in users),
            insert_organization(ACME, "Acme", ALICE),
            insert_member(ACME, ALICE, "admin"),
            insert_member(ACME, BORIS, "admin"),
            insert_member(ACME, CLARA, "recruiter"),
            insert_member(ACME, DENIS, "hiring_manager", "inactive"),
            # The old service let another admin switch the owner off.
            insert_organization(OLD_OWNER, "Old owner", BORIS),
            insert_member(OLD_OWNER, BORIS, "recruiter", "inactive"),
            insert_member(OLD_OWNER, DENIS, "hiring_manager"),
            # This is how a closed organization looks in the copy after a downgrade.
            insert_organization(CLOSED, "Closed", CLARA),
            insert_member(CLOSED, CLARA, "admin", "inactive"),
        )
    )
    command.upgrade(alembic_config, BEFORE_REMOVAL)

    state = rows_as_text(WORKSPACES_WITH_MEMBERS)
    organizations = [row for row in state if row[1] == "organization"]
    assert [(row[0], row[5], *row[6:]) for row in organizations] == [
        (ACME, "active", ALICE, "owner", "active", "True"),
        (ACME, "active", BORIS, "admin", "active", "True"),
        (ACME, "active", CLARA, "member", "active", "True"),
        (ACME, "active", DENIS, "member", "inactive", "False"),
        (OLD_OWNER, "active", BORIS, "owner", "active", "True"),
        (OLD_OWNER, "active", DENIS, "member", "active", "True"),
        (CLOSED, "closed", CLARA, "owner", "active", "True"),
    ]
    assert {row[2:5] for row in organizations if row[0] == ACME} == {("Acme", ALICE, "90")}
    personal = [(row[3], row[6], row[7]) for row in state if row[1] == "personal"]
    assert sorted(personal) == [(user, user, "owner") for user, _ in users]
    # The hiring flow keeps its detailed roles, and the owner is an active admin there too.
    legacy = rows_as_text(LEGACY_MEMBERS)
    assert {(OLD_OWNER, BORIS, "admin", "active"), (OLD_OWNER, DENIS, "hiring_manager", "active")} <= set(legacy)

    # A repeated migration adds nothing, and neither do its statements when they run again.
    command.upgrade(alembic_config, BEFORE_REMOVAL)
    asyncio.run(execute(*ScriptDirectory.from_config(alembic_config).get_revision(WORKSPACES).module.FILL))
    assert rows_as_text(WORKSPACES_WITH_MEMBERS) == state

    # A rollback keeps what the hiring flow reads, and the next upgrade restores the organizations from it.
    command.downgrade(alembic_config, BEFORE_WORKSPACES)
    assert rows_as_text(LEGACY_MEMBERS) == legacy
    command.upgrade(alembic_config, BEFORE_REMOVAL)
    restored = rows_as_text(WORKSPACES_WITH_MEMBERS)
    assert [row for row in restored if row[1] == "organization"] == organizations
    command.upgrade(alembic_config, "head")
    start_and_check_readiness()


PLANS = (
    "SELECT w.kind, coalesce(u.username, w.name), s.plan, s.status, s.seats, s.interviews_per_seat, s.period_end,"
    " s.period_start = w.created_at FROM subscriptions s JOIN workspaces w ON w.id = s.workspace_id"
    " LEFT JOIN users u ON u.id = w.owner_user_id AND w.kind = 'personal' ORDER BY 1 DESC, 2"
)
OLD_PLANS = "SELECT username, subscription_tier FROM users UNION ALL SELECT name, plan FROM organizations ORDER BY 1"


def insert_invitation(organization_id: str, name: str, status: str, expires: str) -> str:
    return (
        "INSERT INTO workspace_invitations (id, workspace_id, email, role, token_hash, status, expires_at)"
        f" VALUES (gen_random_uuid(), '{organization_id}', '{name}', 'member', '{name}', '{status}',"
        f" now() + interval '{expires}')"
    )


def test_old_plans_become_subscriptions(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(
        execute(
            *(insert_user(*user) for user in ((ALICE, "alice"), (BORIS, "boris"), (CLARA, "clara"), (DENIS, "denis"))),
            "UPDATE users SET subscription_tier = 'pro' WHERE username = 'boris'",
            "UPDATE users SET subscription_tier = 'team' WHERE username = 'clara'",
            "UPDATE users SET subscription_tier = 'unknown' WHERE username = 'denis'",
            insert_organization(ACME, "Acme", ALICE),
            insert_member(ACME, ALICE, "admin"),
            insert_member(ACME, BORIS, "recruiter"),
            insert_member(ACME, CLARA, "recruiter", "inactive"),
            insert_organization(OLD_OWNER, "Free", BORIS),
            insert_member(OLD_OWNER, BORIS, "admin"),
            "UPDATE organizations SET plan = 'free' WHERE name = 'Free'",
            insert_organization(CLOSED, "Pro", CLARA),
            insert_member(CLOSED, CLARA, "admin"),
            "UPDATE organizations SET plan = 'pro' WHERE name = 'Pro'",
        )
    )
    command.upgrade(alembic_config, WORKSPACES)
    invitations = (
        insert_invitation(ACME, "valid", "pending", "1 day"),
        insert_invitation(ACME, "late", "pending", "-1 day"),
        insert_invitation(ACME, "revoked", "revoked", "1 day"),
    )
    asyncio.run(execute(*invitations))
    old = query(OLD_PLANS)
    command.upgrade(alembic_config, BEFORE_REMOVAL)

    plans = [tuple(row) for row in query(PLANS)]
    assert plans == [
        ("personal", "alice", "trial", "active", 1, None, None, True),
        ("personal", "boris", "pro", "active", 1, None, None, False),
        ("personal", "clara", "pro", "active", 1, None, None, False),
        ("personal", "denis", "trial", "active", 1, None, None, True),
        # Two active members and one valid invitation.
        ("organization", "Acme", "team", "active", 3, 20, None, False),
        ("organization", "Free", None, "inactive", None, None, None, None),
        ("organization", "Pro", "team", "active", 1, 20, None, False),
    ]
    assert query("SELECT count(*) FROM workspaces") == [(len(plans),)]

    asyncio.run(execute(*ScriptDirectory.from_config(alembic_config).get_revision(SUBSCRIPTIONS).module.FILL))
    assert [tuple(row) for row in query(PLANS)] == plans
    command.downgrade(alembic_config, WORKSPACES)
    assert query(OLD_PLANS) == old
    command.upgrade(alembic_config, BEFORE_REMOVAL)
    assert [tuple(row) for row in query(PLANS)] == plans
    command.upgrade(alembic_config, "head")
    start_and_check_readiness()


def test_old_cvs_move_to_the_personal_workspace_and_are_analyzed_again(
    clean_database: None, alembic_config: Config
) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    uploads = (
        (1, ALICE, "completed", "NULL"),
        (2, ALICE, "failed", "'INVALID_PDF'"),
        (3, ALICE, "processing", "NULL"),
        (4, BORIS, "failed", "NULL"),
    )
    asyncio.run(
        execute(
            insert_user(ALICE, "alice"),
            insert_user(BORIS, "boris"),
            *(
                "INSERT INTO user_cv_uploads (id, user_id, correlation_id, s3_object_key, original_filename, status,"
                f" error_code, created_at) VALUES (gen_random_uuid(), '{user}', gen_random_uuid(), 'cvs/{number}.pdf',"
                f" '{number}.pdf', '{status}', {error_code}, '2026-01-0{number} 12:00+00')"
                for number, user, status, error_code in uploads
            ),
        )
    )
    command.upgrade(alembic_config, BEFORE_REMOVAL)
    # The analyzed data was in MongoDB, so the file is analyzed again. It is due at once.
    assert query(
        "SELECT d.object_key, u.username, d.original_filename, d.status, d.error_code,"
        " d.analysis_requested_at < now() - interval '15 minutes', d.created_at = o.created_at"
        " FROM cv_documents d JOIN workspaces w ON w.id = d.workspace_id AND w.kind = 'personal'"
        " JOIN users u ON u.id = w.owner_user_id AND u.id = d.user_id"
        " JOIN user_cv_uploads o ON o.id = d.id AND o.correlation_id = d.correlation_id ORDER BY 1"
    ) == [
        ("cvs/1.pdf", "alice", "1.pdf", "pending", None, True, True),
        ("cvs/2.pdf", "alice", "2.pdf", "failed", "INVALID_PDF", True, True),
        ("cvs/3.pdf", "alice", "3.pdf", "pending", None, True, True),
        ("cvs/4.pdf", "boris", "4.pdf", "failed", "CV_ANALYSIS_ERROR", True, True),
    ]
    command.downgrade(alembic_config, BEFORE_CV_DOCUMENTS)
    assert query("SELECT count(*) FROM user_cv_uploads") == [(4,)]


def test_waiting_secrets_of_the_old_version_expire(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_OUTBOX_EXPIRY)
    asyncio.run(
        execute(
            *(
                "INSERT INTO outbox_messages (message_id, message_type, exchange, routing_key, body, is_sensitive,"
                f" published_at) VALUES (gen_random_uuid(), 'Task', '', 'queue', '{{}}', {is_sensitive}, {published})"
                for is_sensitive, published in (("true", "NULL"), ("true", "now()"), ("false", "NULL"))
            )
        )
    )
    command.upgrade(alembic_config, "head")
    lifetimes = query("SELECT secret_expires_at - created_at = interval '1 day' FROM outbox_messages ORDER BY id")
    assert lifetimes == [(True,), (None,), (None,)]


def test_published_cv_jobs_lose_the_person(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_CV_JOB_ERASURE)
    asyncio.run(
        execute(
            *(
                "INSERT INTO outbox_messages (message_id, message_type, exchange, routing_key, body, published_at)"
                f" VALUES (gen_random_uuid(), '{message_type}', '', 'queue', '{{\"user_id\": \"robin\"}}', {published})"
                for message_type, published in (
                    ("CVAnalysisJobMessage", "now()"),
                    ("CVAnalysisJobMessage", "NULL"),
                    ("ReportTextsRequested", "now()"),
                )
            )
        )
    )
    command.upgrade(alembic_config, "head")
    stored = query(
        "SELECT body, is_sensitive, secret_expires_at - created_at = interval '7 days' FROM outbox_messages ORDER BY id"
    )
    # The dispatcher erases the pending one after its publication.
    assert stored == [({}, True, None), ({"user_id": "robin"}, True, True), ({"user_id": "robin"}, False, None)]


def test_usage_changes_no_subscription_and_can_be_rolled_back(clean_database: None, alembic_config: Config) -> None:
    subscriptions = "SELECT workspace_id, plan, status, period_start, period_end, seats FROM subscriptions ORDER BY 1"
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(execute(insert_user(ALICE, "alice"), insert_user(BORIS, "boris")))
    command.upgrade(alembic_config, BEFORE_USAGE)
    tables = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    stored, before = query(subscriptions), query(tables)
    assert [row.plan for row in stored] == ["trial", "trial"]
    command.upgrade(alembic_config, USAGE)
    assert query(subscriptions) == stored
    # A period appears with its first interview, so the old accounts start with an unused trial.
    assert query("SELECT count(*) FROM usage_periods") == [(0,)]
    assert query("SELECT count(*) FROM model_prices") == [(0,)]
    command.downgrade(alembic_config, BEFORE_USAGE)
    assert (query(subscriptions), query(tables)) == (stored, before)
    assert query("SELECT count(*) FROM pg_proc WHERE proname = 'refuse_credit_ledger_change'") == [(0,)]


def test_payments_change_no_subscription_and_can_be_rolled_back(clean_database: None, alembic_config: Config) -> None:
    subscriptions = "SELECT workspace_id, plan, status, period_start, period_end, seats FROM subscriptions ORDER BY 1"
    schema_objects = (
        "SELECT c.relname, a.attname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " JOIN pg_attribute a ON a.attrelid = c.oid AND NOT a.attisdropped WHERE n.nspname = 'public' ORDER BY 1, 2"
    )
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(execute(insert_user(ALICE, "alice")))
    command.upgrade(alembic_config, BEFORE_PAYMENTS)
    stored, before = query(subscriptions), query(schema_objects)
    command.upgrade(alembic_config, PAYMENTS)
    assert query(subscriptions) == stored
    asyncio.run(
        execute(
            "INSERT INTO paid_subscriptions (id, customer_id, workspace_id, plan, seats, status, started_at,"
            " paid_period_end) SELECT 'sub_1', 'cus_1', workspace_id, 'pro', 1, 'active', now(),"
            " now() + interval '1 month' FROM subscriptions",
            "UPDATE subscriptions SET plan = 'pro', paid_subscription_id = 'sub_1',"
            " period_end = now() + interval '37 days'",
        )
    )
    paid = query(subscriptions)
    command.downgrade(alembic_config, BEFORE_PAYMENTS)
    assert (query(subscriptions), query(schema_objects)) == (paid, before)


def test_rolled_back_packs_leave_their_interviews_in_the_periods(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(execute(insert_user(ALICE, "alice")))
    command.upgrade(alembic_config, PACKS)
    reservations = (
        ("used", None),
        ("settled", "pack"),
        ("settled", "pack"),
        ("reserved", "pack"),
        ("released", "pack"),
    )
    asyncio.run(
        execute(
            "INSERT INTO usage_periods (id, workspace_id, plan, starts_at, interview_limit, used)"
            " SELECT gen_random_uuid(), id, 'trial', now(), 1, 1 FROM workspaces",
            "INSERT INTO interview_packs (id, workspace_id, payment_id, interviews, used, reserved, purchased_at,"
            " expires_at) SELECT gen_random_uuid(), id, 'pi_1', 5, 2, 1, now(), now() + interval '1 day'"
            " FROM workspaces",
            *(
                "INSERT INTO usage_reservations (id, operation_id, period_id, pack_id, amount, status, expires_at)"
                f" SELECT gen_random_uuid(), gen_random_uuid(), p.id, {'k.id' if source else 'NULL'}, 1,"
                f" '{'settled' if status == 'used' else status}', now() FROM usage_periods p, interview_packs k"
                for status, source in reservations
            ),
            "INSERT INTO payment_issues (id, kind, external_id, details, created_at)"
            " SELECT gen_random_uuid(), kind, 'x', '{}', now()"
            " FROM unnest(ARRAY['pack_mismatch', 'unknown_plan']) kind",
        )
    )
    command.downgrade(alembic_config, PAYMENTS)
    assert [tuple(row) for row in query("SELECT interview_limit, used, reserved FROM usage_periods")] == [(4, 3, 1)]
    assert [tuple(row) for row in query("SELECT kind FROM payment_issues")] == [("unknown_plan",)]
    command.upgrade(alembic_config, "head")
    assert query("SELECT id FROM interview_packs") == []


def test_open_payment_pages_survive_the_new_table(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(execute(insert_user(ALICE, "alice")))
    command.upgrade(alembic_config, PACKS)
    asyncio.run(
        execute(
            "INSERT INTO payment_customers (workspace_id, customer_id, open_checkout_id)"
            " SELECT id, 'cus_1', 'cs_1' FROM workspaces"
        )
    )
    command.upgrade(alembic_config, "head")
    assert [tuple(row) for row in query("SELECT id, kind FROM payment_checkouts")] == [("cs_1", "plan")]
    asyncio.run(
        execute(
            "INSERT INTO payment_checkouts (id, workspace_id, kind) SELECT 'cs_2', id, 'pack' FROM workspaces",
            "INSERT INTO payment_issues (id, kind, external_id, details, created_at)"
            " SELECT gen_random_uuid(), kind, 'x', '{}', now() FROM unnest(ARRAY['wrong_plan', 'payment_dispute',"
            " 'seats_not_restored', 'unknown_plan']) kind",
        )
    )
    command.downgrade(alembic_config, PACKS)
    assert [tuple(row) for row in query("SELECT open_checkout_id FROM payment_customers")] == [("cs_1",)]
    assert [tuple(row) for row in query("SELECT kind FROM payment_issues")] == [("unknown_plan",)]


def test_quizzes_can_be_rolled_back(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(execute(insert_user(ALICE, "alice")))
    command.upgrade(alembic_config, BEFORE_QUIZZES)
    before = schema()
    command.upgrade(alembic_config, QUIZZES)
    asyncio.run(
        execute(
            "INSERT INTO quizzes (id, workspace_id, user_id, topic_title, level, language, question_count, status,"
            " requests, idempotency_key, request_hash, created_at) SELECT gen_random_uuid(), id, owner_user_id, 'SQL',"
            " 'junior', 'en', 3, 'ready', 1, 'key', 'hash', now() FROM workspaces",
            "INSERT INTO usage_periods (id, workspace_id, plan, starts_at, interview_limit)"
            " SELECT gen_random_uuid(), id, 'trial', now(), 3 FROM workspaces",
            "INSERT INTO quiz_uses (quiz_id, period_id) SELECT q.id, p.id FROM quizzes q, usage_periods p",
        )
    )
    command.downgrade(alembic_config, BEFORE_QUIZZES)
    assert schema() == before
    assert query("SELECT interview_limit, used FROM usage_periods") == [(3, 0)]
    command.upgrade(alembic_config, "head")
    assert query("SELECT 1 FROM quizzes") == []


def test_former_members_get_the_terms_of_the_deletion(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(execute(insert_user(ALICE, "alice"), insert_user(BORIS, "boris")))
    command.upgrade(alembic_config, BEFORE_RETENTION)
    context = '{"cv": {"specialization": "Backend", "skills": ["Python"], "experience": []}, "level": "middle"}'
    asyncio.run(
        execute(
            "INSERT INTO workspace_members (workspace_id, user_id, role, status, left_at)"
            f" SELECT id, '{BORIS}', 'member', 'inactive', '2026-12-01 12:00+00' FROM workspaces"
            f" WHERE owner_user_id = '{ALICE}'",
            *(
                "INSERT INTO interview_sessions (id, workspace_id, user_id, title, status, context, idempotency_key,"
                f" request_hash, created_at, start_deadline) SELECT gen_random_uuid(), id, {user}, '{title}',"
                f" 'completed', {value}, '{title}', '', now(), now() FROM workspaces WHERE owner_user_id = '{ALICE}'"
                for title, user, value in (
                    ("active", f"'{ALICE}'", f"'{context}'"),
                    ("deleted", "NULL", "NULL"),
                    ("former", f"'{BORIS}'", f"'{context}'"),
                )
            ),
        )
    )
    command.upgrade(alembic_config, "head")
    assert query(
        "SELECT title, texts_expire_at = '2026-12-31 12:00+00', context -> 'cv' -> 'skills', context ->> 'level'"
        " FROM interview_sessions ORDER BY title"
    ) == [
        ("active", None, ["Python"], "middle"),
        ("deleted", None, None, None),
        ("former", True, [], "middle"),
    ]
    assert query(
        "SELECT title, only_cv FROM runtime_erasures JOIN interview_sessions ON id = session_id ORDER BY 1"
    ) == [
        ("deleted", False),
        ("former", True),
    ]
    # Nobody looks inactive on the first day.
    assert query("SELECT count(*) FROM users WHERE last_active_at > now() - interval '1 hour'") == [(2,)]
    command.downgrade(alembic_config, BEFORE_RETENTION)


HIRING_TABLES = "SELECT relname FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace ORDER BY 1"
VACANCY, TEMPLATE, INVITATION, ATTEMPT = (f"00000000-0000-4000-8000-0000000000b{number}" for number in range(1, 5))


def insert_attempt(organization_id: str, user_id: str) -> tuple[str, ...]:
    """One candidate with a CV and a decision, so every foreign key of the hiring flow is in use."""
    return (
        "INSERT INTO vacancies (id, organization_id, title, job_description, seniority, language, created_by)"
        f" VALUES ('{VACANCY}', '{organization_id}', 'Backend', 'Text', 'middle', 'en', '{user_id}')",
        "INSERT INTO assessment_templates (id, vacancy_id, version, snapshot, created_by)"
        f" VALUES ('{TEMPLATE}', '{VACANCY}', 1, '{{}}', '{user_id}')",
        "INSERT INTO candidate_invitations (id, organization_id, vacancy_id, template_id, template_version, token_hash,"
        f" candidate_email_normalized, expires_at, created_by) VALUES ('{INVITATION}', '{organization_id}',"
        f" '{VACANCY}', '{TEMPLATE}', 1, 'hash', 'candidate@example.com', now(), '{user_id}')",
        "INSERT INTO candidate_attempts (id, invitation_id, candidate_email_normalized, consent_version, consented_at)"
        f" VALUES ('{ATTEMPT}', '{INVITATION}', 'candidate@example.com', '1', now())",
        "INSERT INTO assessment_cv_uploads (id, attempt_id, correlation_id, s3_object_key)"
        f" VALUES (gen_random_uuid(), '{ATTEMPT}', gen_random_uuid(), 'assessment-cvs/1.pdf')",
        "INSERT INTO human_decisions (id, attempt_id, decision, actor_user_id)"
        f" VALUES (gen_random_uuid(), '{ATTEMPT}', 'hold', '{user_id}')",
        "INSERT INTO human_decision_history (id, attempt_id, decision, actor_user_id, version)"
        f" VALUES (gen_random_uuid(), '{ATTEMPT}', 'hold', '{user_id}', 1)",
    )


def insert_old_state(alembic_config: Config) -> None:
    """The database of the first milestone with an organization that recruits, upgraded to the last hiring revision."""
    command.upgrade(alembic_config, BEFORE_WORKSPACES)
    asyncio.run(
        execute(
            insert_user(ALICE, "alice"),
            insert_user(BORIS, "boris"),
            "UPDATE users SET role = 'ADMIN' WHERE username = 'boris'",
            "UPDATE users SET subscription_tier = 'pro' WHERE username = 'alice'",
            insert_organization(ACME, "Acme", ALICE),
            insert_member(ACME, ALICE, "admin"),
            insert_member(ACME, BORIS, "recruiter"),
            *insert_attempt(ACME, ALICE),
            "INSERT INTO user_cv_uploads (id, user_id, correlation_id, s3_object_key)"
            f" VALUES (gen_random_uuid(), '{ALICE}', gen_random_uuid(), 'cvs/1.pdf')",
            f"INSERT INTO referral_codes (code, owner_user_id) VALUES ('CODE', '{ALICE}')",
        )
    )
    command.upgrade(alembic_config, BEFORE_REMOVAL)


def test_removal_of_the_hiring_flow_keeps_the_data_of_core(clean_database: None, alembic_config: Config) -> None:
    insert_old_state(alembic_config)
    kept = (WORKSPACES_WITH_MEMBERS, PLANS, "SELECT id, object_key, status FROM cv_documents")
    before, tables = [query(statement) for statement in kept], query(HIRING_TABLES)

    command.upgrade(alembic_config, "head")

    assert [query(statement) for statement in kept] == before
    assert {row.relname for row in query(HIRING_TABLES)} == {*Base.metadata.tables, "alembic_version"}
    assert query("SELECT column_name FROM information_schema.columns WHERE column_name = 'mongo_document_id'") == []
    # Only the administrator logs in again, because the tokens carry the old name of the role.
    assert query("SELECT username, role::text, auth_version FROM users ORDER BY 1") == [
        ("alice", "USER", 0),
        ("boris", "PLATFORM_ADMIN", 1),
    ]
    assert query("SELECT unnest(enum_range(NULL::userrole))::text") == [("USER",), ("PLATFORM_ADMIN",)]
    start_and_check_readiness()

    # A rollback has no candidates any more, but the older revisions find the organizations, the plans and the CVs.
    command.downgrade(alembic_config, BEFORE_REMOVAL)
    assert query(HIRING_TABLES) == tables
    assert query("SELECT count(*) FROM candidate_attempts") == [(0,)]
    assert query("SELECT username, role::text, auth_version FROM users ORDER BY 1") == [
        ("alice", "USER", 0),
        ("boris", "ADMIN", 2),
    ]
    assert query(OLD_PLANS) == [("Acme", "team"), ("alice", "pro"), ("boris", "free")]
    command.downgrade(alembic_config, BEFORE_WORKSPACES)
    command.upgrade(alembic_config, "head")
    organizations = [row[2:] for row in before[0] if row.kind == "organization"]
    assert [row[2:] for row in query(WORKSPACES_WITH_MEMBERS) if row.kind == "organization"] == organizations
    assert [row[:4] for row in query(PLANS)] == [row[:4] for row in before[1]]
    assert query("SELECT id, object_key, status FROM cv_documents") == before[2]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (insert_organization(CLOSED, "Lost", ALICE), f"organizations have no workspace.*{CLOSED}"),
        (insert_member(ACME, CLARA, "recruiter"), f"members of organizations are not in the workspace.*{ACME}/{CLARA}"),
    ],
)
def test_removal_stops_when_something_was_not_copied(
    clean_database: None, alembic_config: Config, change: str, message: str
) -> None:
    insert_old_state(alembic_config)
    asyncio.run(execute(insert_user(CLARA, "clara"), change))
    with pytest.raises(DBAPIError, match=message):
        command.upgrade(alembic_config, "head")
    assert query("SELECT version_num FROM alembic_version") == [(BEFORE_REMOVAL,)]
    assert query("SELECT count(*) FROM candidate_attempts") == [(1,)]


def test_removal_accepts_the_copy_of_an_erased_organization(clean_database: None, alembic_config: Config) -> None:
    """The old retention left it when a candidate still referred to it."""
    insert_old_state(alembic_config)
    asyncio.run(
        execute(
            insert_organization(CLOSED, "Erased", ALICE),
            insert_member(CLOSED, ALICE, "admin", "inactive"),
            "INSERT INTO audit_records (action, actor_user_id, target_type, target_id)"
            f" VALUES ('workspace.erased', '{ALICE}', 'workspace', '{CLOSED}')",
        )
    )
    command.upgrade(alembic_config, REMOVAL)
    assert query("SELECT version_num FROM alembic_version") == [(REMOVAL,)]
    assert query(f"SELECT 1 FROM workspaces WHERE id = '{CLOSED}'") == []


def test_repeated_upgrade_changes_nothing(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    before = schema()
    command.upgrade(alembic_config, "head")
    assert schema() == before


def test_outbox_and_inbox_can_be_rolled_back(clean_database: None, alembic_config: Config) -> None:
    tables = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    command.upgrade(alembic_config, LAST_USER_MANAGEMENT_REVISION)
    before = query(tables)
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, LAST_USER_MANAGEMENT_REVISION)
    assert query(tables) == before


def test_migrations_match_the_models_of_core(migrated_database: None, alembic_config: Config) -> None:
    """Raises when autogenerate finds a difference, for example a table that no model knows."""
    command.check(alembic_config)


def test_every_table_has_one_owner(migrated_database: None) -> None:
    def table_names(connection: Connection) -> set[str]:
        return set(inspect(connection).get_table_names())

    async def run() -> set[str]:
        engine = create_async_engine(PostgresSettings().url)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(table_names)
        finally:
            await engine.dispose()

    assert asyncio.run(run()) == set(Base.metadata.tables) | {"alembic_version"}
