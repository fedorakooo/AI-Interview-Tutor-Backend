"""A person deletes one own interview of the personal workspace."""

from uuid import UUID, uuid4

import httpx

from platform_core.training.domain.session import SessionStatus
from tests.integration_tests.assessment.conftest import WEAK, Reports, completed
from tests.integration_tests.assessment.test_history import DETAILS, answer, body, read
from tests.integration_tests.assessment.test_progress import progress
from tests.integration_tests.identity.conftest import Session

LEDGER = "SELECT kind, interviews FROM credit_ledger WHERE workspace_id = :id AND interviews IS NOT NULL ORDER BY id"


async def delete(workspace_id: str, by: Session, session_id: str) -> httpx.Response:
    return await by.request("DELETE", f"/workspaces/{workspace_id}/interview-sessions/{session_id}")


async def finish(reports: Reports, person: Session, workspace_id: str | None = None) -> str:
    """Return the id of an interview that was started, charged and assessed."""
    session_id = await reports.interview(person, workspace_id)
    await reports.report_start(session_id, reports.now)
    await reports.score(session_id, levels=WEAK)
    await reports.deliver(await reports.texts(session_id))
    await reports.deliver_end(session_id)
    return session_id


async def test_deleted_interview_disappears_and_still_counts_as_used(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    deleted, kept = await finish(reports, robin), await finish(reports, robin)
    await reports.complain(personal, robin, deleted)
    used, ledger = await reports.counters(personal), await reports.query(LEDGER, id=UUID(personal))
    assert used == (2, 0)

    response = await delete(personal, robin, deleted)
    assert (response.status_code, response.content) == (204, b"")

    assert [item["id"] for item in (await body(personal, robin))["interviews"]] == [kept]
    for part in DETAILS:
        assert (await read(personal, robin, deleted, part)).status_code == 404
    results = [item for topic in await progress(personal, robin) for item in topic["results"]]
    assert {item["session_id"] for item in results} == {kept}
    assert await reports.query("SELECT 1 FROM assessments WHERE session_id = :id", id=UUID(deleted)) == []
    assert await reports.query("SELECT 1 FROM assessment_feedback") == []
    reports.wait(minutes=1)
    assert await reports.erase_in_runtime() == [(deleted, "all")]
    assert (await reports.counters(personal), await reports.query(LEDGER, id=UUID(personal))) == (used, ledger)
    assert (await reports.audit(personal))[-1].action == "training.session_deleted"
    assert answer(await delete(personal, robin, deleted)) == (404, "INTERVIEW_SESSION_NOT_FOUND")


async def test_late_messages_do_not_bring_a_deleted_interview_back(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await finish(reports, robin)
    assert (await delete(personal, robin, session_id)).status_code == 204

    await reports.report_start(session_id, reports.now)
    for outcome in (SessionStatus.COMPLETED, SessionStatus.ABANDONED, SessionStatus.FAILED):
        await reports.report_finish(session_id, outcome)
    await reports.deliver(completed(session_id))
    assert not await reports.collect()

    assert (await body(personal, robin))["interviews"] == []
    assert await reports.counters(personal) == (1, 0)


async def test_late_start_of_a_deleted_expired_interview_is_charged(reports: Reports) -> None:
    """Core took the interview for expired, because the message about its start was late."""
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id, started_at = await reports.interview(robin), reports.now
    reports.wait(hours=1)
    assert await reports.expire() == 1
    assert await reports.counters(personal) == (0, 0)
    assert (await delete(personal, robin, session_id)).status_code == 204

    await reports.report_start(session_id, started_at)

    assert await reports.counters(personal) == (1, 0)


async def test_interview_that_goes_on_cannot_be_deleted(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await reports.interview(robin)
    assert answer(await delete(personal, robin, session_id)) == (409, "INTERVIEW_SESSION_NOT_FINISHED")
    await reports.report_start(session_id, reports.now)
    assert answer(await delete(personal, robin, session_id)) == (409, "INTERVIEW_SESSION_NOT_FINISHED")
    assert await reports.query("SELECT 1 FROM runtime_erasures") == []


async def test_only_an_own_interview_of_the_personal_workspace_can_be_deleted(reports: Reports) -> None:
    owner, robin = await reports.person("alice"), await reports.person("robin")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    shared, own = await finish(reports, owner, acme), await finish(reports, owner)

    assert answer(await delete(acme, owner, shared)) == (403, "INTERVIEW_KEPT_BY_ORGANIZATION")
    for workspace_id, session_id in (
        (await reports.personal(owner), shared),
        (await reports.personal(owner), str(uuid4())),
        (await reports.personal(robin), own),
        (acme, own),
    ):
        by = robin if workspace_id != await reports.personal(owner) else owner
        assert (await delete(workspace_id, by, session_id)).status_code == 404
    assert len(await reports.query("SELECT 1 FROM interview_sessions")) == 2
