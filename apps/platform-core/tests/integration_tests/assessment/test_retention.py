"""How long an organization keeps the data of its members. The clock of the test moves, and nobody waits."""

from datetime import datetime
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.application.erasure import LimitSessionsOfFormerMember
from platform_core.workspaces.public import IRetentionStep
from platform_core.workspaces.retention import ApplyRetention
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork
from tests.integration_tests.assessment.conftest import Reports
from tests.integration_tests.identity.conftest import Session


async def prepare(reports: Reports) -> tuple[Session, str]:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    return owner, acme


async def finish(reports: Reports, person: Session, workspace_id: str) -> str:
    """Return the id of an interview with a report, a text and a complaint."""
    session_id = await reports.finished_report(person, workspace_id)
    assert (await reports.complain(workspace_id, person, session_id)).status_code == 200
    await reports.deliver_end(session_id)
    return session_id


async def remove(reports: Reports, workspace_id: str, owner: Session, member: Session) -> None:
    response = await owner.request("DELETE", f"/workspaces/{workspace_id}/members/{member.user_id}")
    assert response.status_code == 204, response.text


async def sessions(reports: Reports) -> set[str]:
    return {row.id for row in await reports.query("SELECT id::text FROM interview_sessions")}


async def has_texts(reports: Reports, session_id: str) -> bool:
    """Tell whether the texts, the complaint and the transcript are there. They disappear only together."""
    [row] = await reports.query(
        "SELECT (SELECT count(*) FROM assessment_details WHERE assessment_id = assessments.id) AS details,"
        " (SELECT count(*) FROM assessment_feedback WHERE assessment_id = assessments.id) AS feedback"
        " FROM assessments WHERE session_id = :id",
        id=UUID(session_id),
    )
    found = {row.details == 1, row.feedback == 1, session_id in reports.runtime.results}
    assert len(found) == 1
    return found.pop()


async def test_interview_lives_until_the_term_of_the_organization(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    old = await finish(reports, owner, acme)
    personal = await finish(reports, owner, await reports.personal(owner))
    reports.wait(days=10)
    newer = await finish(reports, owner, acme)

    reports.wait(days=354)
    await reports.apply_retention()
    assert await sessions(reports) == {old, newer, personal}

    reports.wait(days=2)
    await reports.apply_retention()
    assert await sessions(reports) == {newer, personal}
    assert await reports.erase_in_runtime() == [(old, "all")]
    rows = await reports.query("SELECT session_id::text FROM assessments")
    assert {row.session_id for row in rows} == {newer, personal}


async def test_organization_can_shorten_the_term(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    await finish(reports, owner, acme)
    await reports.add_cv(acme, owner)
    kept = await reports.add_cv(await reports.personal(owner), owner)
    assert (await owner.request("PATCH", f"/workspaces/{acme}", json={"retention_days": 30})).status_code == 200

    reports.wait(days=31)
    await reports.apply_retention()

    assert await sessions(reports) == set()
    assert [row.id for row in await reports.query("SELECT id::text FROM cv_documents")] == [kept]
    assert len(await reports.query("SELECT 1 FROM cv_file_deletions")) == 1


async def test_former_member_leaves_only_the_scores_until_the_term(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    robin = await reports.join(acme, owner, "robin")
    await reports.accept(robin)
    cv_id = await reports.add_cv(acme, robin)
    version = await reports.system_version(acme, robin)
    with_cv = await reports.started(acme, robin, version, cv_id=cv_id, level="middle", language="en")
    await reports.score(with_cv)
    await reports.deliver(await reports.texts(with_cv))
    assert (await reports.complain(acme, robin, with_cv)).status_code == 200
    await reports.deliver_end(with_cv)
    others = await finish(reports, owner, acme)

    await remove(reports, acme, owner, robin)
    reports.wait(minutes=1)

    # The CV disappears at once, also its copies in the interview and in Runtime.
    assert await reports.query("SELECT 1 FROM cv_documents") == []
    assert await reports.query("SELECT 1 FROM interview_sessions WHERE context::text LIKE '%Northwind%'") == []
    assert await reports.erase_in_runtime() == [(with_cv, "cv")]
    [row] = await reports.query("SELECT context FROM interview_sessions WHERE id = :id", id=UUID(with_cv))
    assert row.context["cv"] == {"specialization": None, "skills": [], "experience": []}

    reports.wait(days=29)
    assert not await reports.erase_expired_texts()
    assert await has_texts(reports, with_cv)

    reports.wait(days=2)
    await reports.erase_expired_texts()
    assert await reports.erase_in_runtime() == [(with_cv, "all")]
    assert not await has_texts(reports, with_cv)
    assert await has_texts(reports, others)
    assessment = await reports.assessment(with_cv)
    assert (assessment.status, assessment.overall_score, assessment.user_id) == ("ready", 100, robin.user_id)
    assert await reports.verdicts(with_cv) == {"strong": 5}

    reports.wait(days=333)
    await reports.apply_retention()
    assert with_cv in await sessions(reports)
    reports.wait(days=2)
    await reports.apply_retention()
    assert with_cv not in await sessions(reports)


async def test_return_within_30_days_keeps_the_reports(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    robin = await reports.join(acme, owner, "robin")
    session_id = await finish(reports, robin, acme)
    await remove(reports, acme, owner, robin)
    reports.wait(days=29)
    await reports.erase_expired_texts()
    await reports.enter(acme, owner, robin)

    reports.wait(days=2)
    await reports.erase_expired_texts()

    assert await has_texts(reports, session_id)
    path = f"/workspaces/{acme}/interview-sessions/{session_id}/report"
    report = await robin.request("GET", path)
    assert report.status_code == 200, report.text
    assert "A clear summary." in report.text


async def test_return_after_30_days_finds_only_the_scores(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    robin = await reports.join(acme, owner, "robin")
    session_id = await finish(reports, robin, acme)
    await remove(reports, acme, owner, robin)

    reports.wait(days=31)
    # The person comes back a moment before the task runs, and the time is over anyway.
    async with reports.unit_of_work() as uow:
        await LimitSessionsOfFormerMember(TrainingUnitOfWork.sharing, reports.clock).member_joined(
            UUID(acme), robin.user_id, uow
        )
    await reports.erase_expired_texts()
    await reports.erase_in_runtime()
    await reports.enter(acme, owner, robin)

    assert not await has_texts(reports, session_id)
    path = f"/workspaces/{acme}/interview-sessions/{session_id}"
    report = await robin.request("GET", f"{path}/report")
    assert report.status_code == 200, report.text
    assert "A clear summary." not in report.text
    assert (await robin.request("GET", f"{path}/transcript")).status_code == 404


async def test_unfinished_report_ends_with_the_texts(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    robin = await reports.join(acme, owner, "robin")
    generating = await reports.report(robin, acme)
    late_texts = await reports.texts(generating)
    await reports.deliver_end(generating)
    await remove(reports, acme, owner, robin)

    reports.wait(days=31)
    await reports.erase_expired_texts()
    await reports.deliver(late_texts)

    assert (await reports.assessment(generating)).status == "ready_without_narrative"
    assert await reports.query("SELECT 1 FROM assessment_details") == []


async def test_closed_organization_is_erased_after_30_days(reports: Reports) -> None:
    owner, acme = await prepare(reports)
    robin = await reports.join(acme, owner, "robin")
    interviews = {await finish(reports, person, acme) for person in (owner, robin)}
    personal = await finish(reports, robin, await reports.personal(robin))
    await reports.add_cv(acme, robin)
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204

    reports.wait(days=29)
    await reports.apply_retention()
    assert await sessions(reports) == {*interviews, personal}
    assert (await owner.request("DELETE", "/user/me/")).status_code == 409

    reports.wait(days=2)
    await reports.apply_retention()
    assert await sessions(reports) == {personal}
    assert set(await reports.erase_in_runtime()) == {(item, "all") for item in interviews}
    for table in ("workspaces", "organizations"):
        assert await reports.query(f"SELECT 1 FROM {table} WHERE id = :id", id=UUID(acme)) == []
    assert await reports.query("SELECT 1 FROM cv_documents") == []
    assert [row.action for row in await reports.audit(acme)][-1] == "workspace.erased"
    # Nothing refers to the owner any more.
    assert (await owner.request("DELETE", "/user/me/")).status_code == 204


class FailsFor(IRetentionStep):
    def __init__(self, workspace_id: str) -> None:
        self.workspace_id = UUID(workspace_id)
        self.applied: set[UUID] = set()

    async def delete_expired(self, workspace_id: UUID, before: datetime, uow: SqlAlchemyUnitOfWork) -> None:
        if workspace_id == self.workspace_id:
            raise RuntimeError("broken")
        self.applied.add(workspace_id)

    async def erase_workspace(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...


async def test_failure_of_one_organization_does_not_stop_the_others(reports: Reports) -> None:
    owner = await reports.person("alice")
    organizations = [await reports.organization(owner, name) for name in ("First", "Second", "Third")]
    for broken in organizations:
        step = FailsFor(broken)
        await ApplyRetention(lambda: WorkspacesUnitOfWork(reports.session_factory), [step], reports.clock)()
        assert step.applied == {UUID(item) for item in organizations} - {UUID(broken)}
