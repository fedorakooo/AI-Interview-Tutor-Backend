"""The deletion of an account goes on until Interview Runtime has erased every interview of the person."""

import logging
from uuid import UUID

import pytest
from redis.asyncio import Redis

from tests.integration_tests.assessment.conftest import Reports
from tests.integration_tests.identity.conftest import profile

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


async def test_nothing_personal_is_left_after_the_deletion(reports: Reports) -> None:
    """Looks for the person in every table, so a new table with personal data cannot be forgotten."""
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    robin = await reports.join(acme, owner, "robin")
    await reports.accept(robin)
    personal = await reports.personal(robin)
    for workspace_id in (personal, acme):
        await reports.add_cv(workspace_id, robin)
        session_id = await reports.finished_report(robin, workspace_id)
        complaint = await reports.complain(workspace_id, robin, session_id, comment="Private complaint of robin")
        assert complaint.status_code == 200
        await reports.deliver_end(session_id)
        await reports.order_quiz(robin, workspace_id, "Private quiz of robin")

    await reports.delete_account(robin)
    await reports.erase_in_runtime()
    # The storage has confirmed the files, see the tests of the CVs.
    await reports.query("TRUNCATE cv_file_deletions")
    assert await reports.deletion_status(robin) == "completed"

    tables = await reports.query(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
    )
    person = profile("robin")
    markers = [
        person["email"],
        person["phone_number"],
        "Private answer",
        "Private complaint",
        "Private quiz",
        "Northwind",
        "clear summary",
    ]
    found = []
    # The dispatcher erases the body of an email when it is published, and no dispatcher runs here.
    for name in {row.table_name for row in tables} - {"outbox_messages"}:
        # The proof of the deletion and the audit keep the id, which leads to nobody any more.
        ids = [] if name in ("account_deletions", "audit_records") else [str(robin.user_id)]
        rows = await reports.query(
            f'SELECT 1 FROM "{name}" AS item WHERE item::text LIKE ANY (CAST(:patterns AS text[]))',
            patterns=[f"%{marker}%" for marker in markers + ids],
        )
        found += [name] * bool(rows)
    assert found == []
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
        keys = [key async for key in redis.scan_iter()]
    assert not [key for key in keys if person["email"] in key or str(robin.user_id) in key]
