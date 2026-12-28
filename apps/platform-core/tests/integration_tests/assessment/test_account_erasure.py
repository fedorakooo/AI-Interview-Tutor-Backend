"""The deletion of an account goes on until Interview Runtime has erased every interview of the person."""

import logging
from uuid import UUID

import pytest
from redis.asyncio import Redis

from platform_core.candidate_profile.documents.use_cases import AnalysisRequests
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.dispatcher import OutboxDispatcher
from tests.integration_tests.assessment.conftest import Reports
from tests.integration_tests.identity.conftest import Session, profile
from tests.integration_tests.messaging.conftest import Rabbit, broker, rabbit

__all__ = ["broker", "rabbit"]

WAITING = "SELECT session_id::text FROM runtime_erasures ORDER BY session_id"


async def test_outage_of_runtime_only_delays_the_deletion(reports: Reports, caplog: pytest.LogCaptureFixture) -> None:
    robin = await reports.person("robin")
    session_id = await reports.finished_report(robin)
    reports.runtime.is_down = True

    await reports.delete_account(robin)

    assert await reports.erase_in_runtime() == []
    assert await reports.deletion_status(robin) == "erasing"
    reports.runtime.is_down = False
    # The next attempt waits, so a broken Runtime is not asked all the time.
    assert await reports.erase_in_runtime() == []
    reports.wait(minutes=1)
    assert await reports.erase_in_runtime() == [(session_id, "all")]
    assert await reports.deletion_status(robin) == "completed"
    assert await reports.query(WAITING) == []
    assert "robin" not in caplog.text


async def test_stuck_deletion_is_reported_after_a_day(reports: Reports, caplog: pytest.LogCaptureFixture) -> None:
    robin = await reports.person("robin")
    await reports.finished_report(robin)
    reports.runtime.status = 500
    await reports.delete_account(robin)

    reports.wait(hours=23)
    assert await reports.deletion_status(robin) == "erasing"
    assert not [item for item in caplog.records if item.levelno == logging.ERROR]
    reports.wait(hours=2)
    assert await reports.deletion_status(robin) == "erasing"
    [record] = [item for item in caplog.records if item.levelno == logging.ERROR]
    assert "Account deletion is stuck" in record.getMessage()


async def test_running_interview_is_erased_after_its_end(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.interview(robin)
    await reports.report_start(session_id, reports.now)
    reports.runtime.running.add(session_id)

    await reports.delete_account(robin)

    assert await reports.erase_in_runtime() == []
    reports.runtime.running.clear()
    reports.wait(hours=1)
    assert await reports.erase_in_runtime() == [(session_id, "all")]
    assert await reports.deletion_status(robin) == "completed"


async def test_full_erasure_replaces_the_one_of_the_cv(reports: Reports) -> None:
    robin, session_id = await reports.person("robin"), "00000000-0000-4000-8000-000000000001"
    async with reports.unit_of_work() as uow:
        await uow.runtime_erasures.add([UUID(session_id)], reports.now, only_cv=True)
        erasure = await uow.runtime_erasures.take(reports.now)
        assert erasure is not None
    async with reports.unit_of_work() as uow:
        await uow.runtime_erasures.add([UUID(session_id)], reports.now, user_id=robin.user_id)
        await uow.runtime_erasures.add([UUID(session_id)], reports.now, only_cv=True)
        # The answer to the first request comes only now.
        await uow.runtime_erasures.finish(erasure)
        assert await uow.runtime_erasures.has_any(robin.user_id)
    assert await reports.erase_in_runtime() == [(session_id, "all")]


# What still leads to the deleted account, and why. The ids lead to nobody, because the account itself is gone.
TABLES_WITH_THE_USER_ID = {
    "account_deletions": "the proof of the deletion",
    "audit_records": "who did what, for the investigation of an incident",
    "training_templates": "the author of a template that belongs to the organization",
    "training_template_versions": "the same, and a version never changes",
}
TABLES_WITH_THE_PERSONAL_WORKSPACE_ID = {
    "audit_records": "the same record of an action",
    "credit_ledger": "the bookkeeping of the interviews and of the cost of the models",
    "outbox_messages": "the events are deleted 14 days after their publication",
    "paid_subscriptions": "the subscription has to be cancelled at the payment provider after the deletion",
    "payment_checkouts": "the page of the payment has to be closed after the deletion",
}


async def fill_every_table(reports: Reports, robin: Session, owner: Session, acme: str, other: str) -> None:
    """Leave a trace of the person wherever the product can. ``acme`` has robin, and ``other`` only invites."""
    personal = await reports.personal(robin)
    for workspace_id in (personal, acme):
        await reports.add_cv(workspace_id, robin)
        session_id = await reports.finished_report(robin, workspace_id)
        complaint = await reports.complain(workspace_id, robin, session_id, comment="Private complaint of robin")
        assert complaint.status_code == 200
        await reports.deliver_end(session_id)
        await reports.order_quiz(robin, workspace_id, "Private quiz of robin")
        async with reports.unit_of_work() as uow:
            cvs = CandidateProfileUnitOfWork.sharing(uow)
            [cv] = await cvs.cvs.find(UUID(workspace_id), robin.user_id)
            await AnalysisRequests(reports.settings.rabbitmq.cv_analyzer_queue_name).add(cv, cvs)
    draft = {"text": "Python developer for robin", "level": "junior", "language": "en", "duration_minutes": 15}
    for method, path, body in (
        ("POST", f"/workspaces/{personal}/interview-drafts", draft),
        ("POST", f"/workspaces/{personal}/plan-requests", {"plan": "pro"}),
        ("POST", "/user/me/data-export", None),
        ("PUT", "/users/me/source-preferences", {"preferred_format": "book"}),
        ("PUT", "/user/me/notification-preferences", {"email_product": False}),
    ):
        response = await robin.request(method, path, json=body)
        assert response.is_success, (path, response.text)
    await reports.publish(acme, robin, await reports.create(acme, robin))
    await reports.invite(acme, robin, "guest@example.com")
    await reports.invite(other, owner, "robin@example.com")
    for statement in (
        "INSERT INTO payment_customers (workspace_id, customer_id) VALUES (:id, 'cus_1')",
        "INSERT INTO payment_checkouts (id, workspace_id, kind) VALUES ('checkout_1', :id, 'plan')",
        "INSERT INTO paid_subscriptions"
        " (id, customer_id, workspace_id, plan, seats, status, started_at, paid_period_end)"
        " VALUES ('sub_1', 'cus_1', :id, 'pro', 1, 'active', now(), now())",
    ):
        await reports.query(statement, id=UUID(personal))
    refreshed = await robin.refresh()
    assert refreshed.status_code == 200
    robin.access_token = refreshed.json()["access_token"]


async def publish_outbox(reports: Reports, rabbit: Rabbit, broker: BrokerConnection) -> None:
    rows = await reports.query("SELECT DISTINCT routing_key FROM outbox_messages WHERE exchange = ''")
    for row in rows:
        rabbit.queues.add(row.routing_key)
        await rabbit.channel.declare_queue(row.routing_key, durable=True)
    dispatcher = OutboxDispatcher(reports.session_factory, broker)
    while await dispatcher.dispatch():
        pass
    assert await reports.query("SELECT message_type FROM outbox_messages WHERE published_at IS NULL") == []


async def find_tables(reports: Reports, *markers: str) -> set[str]:
    """Look for the texts in every column of every table, whatever the case of the letters is."""
    tables = await reports.query(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
    )
    return {
        row.table_name
        for row in tables
        if await reports.query(
            f'SELECT 1 FROM "{row.table_name}" AS item WHERE item::text ILIKE ANY (CAST(:patterns AS text[])) LIMIT 1',
            patterns=[f"%{marker}%" for marker in markers],
        )
    }


async def test_nothing_personal_is_left_after_the_deletion(
    reports: Reports, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    """Looks for the person in every table, so a new table with personal data cannot be forgotten."""
    owner = await reports.person("alice", first_name="Alice")
    acme, other = await reports.organization(owner), await reports.organization(owner, "Other")
    await reports.allow_self_training(acme, owner)
    robin = await reports.person("robin", first_name="Robinson", second_name="Markerova")
    await reports.enter(acme, owner, robin, "admin")
    await reports.accept(robin)
    await fill_every_table(reports, robin, owner, acme, other)
    personal = await reports.personal(robin)
    # The scan must be able to find the person, so every table that can hold the id has it before the deletion.
    assert await find_tables(reports, str(robin.user_id)) >= {
        "assessment_feedback",
        "assessments",
        "audit_records",
        "consents",
        "cv_documents",
        "data_exports",
        "interview_drafts",
        "interview_sessions",
        "knowledge_profiles",
        "notification_preferences",
        "outbox_messages",
        "quizzes",
        "source_preferences",
        "training_draft_attempts",
        "training_templates",
        "users",
        "workspace_members",
        "workspaces",
    }

    await reports.delete_account(robin)
    await reports.erase_in_runtime()
    # The storage has confirmed the files, see the tests of the CVs.
    await reports.query("TRUNCATE cv_file_deletions")
    assert await reports.deletion_status(robin) == "completed"
    await publish_outbox(reports, rabbit, broker)

    person = profile("robin")
    texts = [
        "robin",
        "Markerova",
        person["phone_number"],
        "Private answer",
        "Private complaint",
        "Private quiz",
        "Northwind",
        "clear summary",
    ]
    assert await find_tables(reports, *texts) == set()
    assert await find_tables(reports, str(robin.user_id)) == TABLES_WITH_THE_USER_ID.keys()
    assert await find_tables(reports, personal) == TABLES_WITH_THE_PERSONAL_WORKSPACE_ID.keys()
    assert reports.runtime.results == {}

    settings = reports.settings.redis
    redis = Redis(
        host=settings.host,
        port=settings.port,
        username=settings.user,
        password=settings.password.get_secret_value(),
        decode_responses=True,
    )
    async with redis:
        stored = {key: str(await redis.get(key)) async for key in redis.scan_iter()}
        lifetimes = [await redis.ttl(key) for key in stored]
    assert stored, "The refresh has stored the hash of the used token"
    markers = [*texts[:3], str(robin.user_id)]
    assert not [
        key for key, value in stored.items() if any(item.lower() in f"{key} {value}".lower() for item in markers)
    ]
    assert min(lifetimes) > 0
