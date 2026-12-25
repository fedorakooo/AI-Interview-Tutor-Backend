from uuid import uuid4

import httpx

from tests.integration_tests.assessment.conftest import Reports, completed
from tests.integration_tests.identity.conftest import Session

ADMIN_URL = "/assessments/admin/feedback"


def answer(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def transcript(admin: Session, feedback_id: str) -> httpx.Response:
    return await admin.request("GET", f"{ADMIN_URL}/{feedback_id}/transcript")


async def test_complaint_reaches_the_platform_team_and_changes_no_score(reports: Reports) -> None:
    robin, admin = await reports.person("robin"), await reports.identity.sign_up("admin", role="PLATFORM_ADMIN")
    personal = await reports.personal(robin)
    session_id = await reports.finished_report(robin)
    before = (await reports.assessment(session_id), await reports.details(session_id))

    created = await reports.complain(personal, robin, session_id)

    assert created.status_code == 200, created.text
    assert (created.json()["comment"], created.json()["transcript_access_granted"]) == ("The score is too low", False)
    assert (await reports.assessment(session_id), await reports.details(session_id)) == before
    body = (await admin.request("GET", ADMIN_URL)).json()
    assert body["total"] == 1
    [item] = body["feedback"]
    assert (item["id"], item["session_id"], item["overall_score"]) == (created.json()["id"], session_id, 100)
    assert (item["user_id"], item["workspace_id"]) == (str(robin.user_id), personal)
    assert "Private answer" not in str(body)


async def test_transcript_needs_the_permission_of_the_author(reports: Reports) -> None:
    robin, admin = await reports.person("robin"), await reports.identity.sign_up("admin", role="PLATFORM_ADMIN")
    personal = await reports.personal(robin)
    session_id = await reports.finished_report(robin)
    feedback_id = (await reports.complain(personal, robin, session_id)).json()["id"]
    reports.runtime.requests.clear()

    assert answer(await transcript(admin, feedback_id)) == (403, "TRANSCRIPT_ACCESS_DENIED")
    # Nobody has even asked for it.
    assert reports.runtime.requests == []
    assert answer(await transcript(admin, str(uuid4()))) == (404, "REPORT_FEEDBACK_NOT_FOUND")

    changed = await reports.complain(personal, robin, session_id, "Please look", transcript_access_granted=True)
    assert changed.json()["id"] == feedback_id
    for _ in range(2):
        opened = await transcript(admin, feedback_id)
        assert (opened.status_code, opened.headers["cache-control"]) == (200, "no-store")
        assert opened.json()["messages"][1]["text"].startswith("Private answer 0 about ")
    records = [row for row in await reports.identity.audit() if row.action == "assessment.transcript_opened"]
    assert [(row.actor_user_id, str(row.target_id)) for row in records] == [(admin.user_id, session_id)] * 2
    assert records[0].details == {"feedback_id": feedback_id}

    await reports.complain(personal, robin, session_id, transcript_access_granted=False)
    assert (await transcript(admin, feedback_id)).status_code == 403


async def test_permission_that_is_taken_back_during_the_request_counts(reports: Reports) -> None:
    robin, admin = await reports.person("robin"), await reports.identity.sign_up("admin", role="PLATFORM_ADMIN")
    personal = await reports.personal(robin)
    session_id = await reports.finished_report(robin)
    created = await reports.complain(personal, robin, session_id, transcript_access_granted=True)

    async def take_it_back() -> None:
        await reports.complain(personal, robin, session_id)

    reports.runtime.on_request = take_it_back

    assert (await transcript(admin, created.json()["id"])).status_code == 403
    assert "assessment.transcript_opened" not in [row.action for row in await reports.identity.audit()]


async def test_transcript_that_cannot_be_read_is_not_recorded_as_opened(reports: Reports) -> None:
    robin, admin = await reports.person("robin"), await reports.identity.sign_up("admin", role="PLATFORM_ADMIN")
    session_id = await reports.finished_report(robin)
    created = await reports.complain(await reports.personal(robin), robin, session_id, transcript_access_granted=True)
    feedback_id = created.json()["id"]

    reports.runtime.is_down = True
    assert answer(await transcript(admin, feedback_id)) == (503, "TRANSCRIPT_UNAVAILABLE")
    reports.runtime.is_down = False
    reports.runtime.results.clear()
    assert answer(await transcript(admin, feedback_id)) == (404, "TRANSCRIPT_NOT_FOUND")
    assert "assessment.transcript_opened" not in [row.action for row in await reports.identity.audit()]


async def test_organization_never_sees_the_complaints_of_its_members(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    boris = await reports.join(acme, owner, "boris", "admin")
    robin = await reports.join(acme, owner, "robin")
    session_id = await reports.finished_report(robin, acme)
    created = await reports.complain(acme, robin, session_id, transcript_access_granted=True)

    for person in (owner, boris, robin):
        assert (await person.request("GET", ADMIN_URL)).status_code == 403
        assert (await transcript(person, created.json()["id"])).status_code == 403
    for person in (owner, boris):
        assert answer(await reports.complain(acme, person, session_id)) == (404, "REPORT_NOT_FOUND")
    assert (await reports.query("SELECT comment FROM assessment_feedback"))[0].comment == "The score is too low"


async def test_only_the_own_finished_report_takes_a_complaint(reports: Reports) -> None:
    robin, boris = await reports.person("robin"), await reports.person("boris")
    personal = await reports.personal(robin)
    session_id = await reports.interview(robin)
    assert answer(await reports.complain(personal, robin, session_id)) == (404, "REPORT_NOT_FOUND")
    await reports.conduct(session_id)
    await reports.deliver(completed(session_id))
    assert answer(await reports.complain(personal, robin, session_id)) == (409, "REPORT_NOT_READY")
    assert await reports.collect()
    assert answer(await reports.complain(personal, robin, session_id)) == (409, "REPORT_NOT_READY")
    await reports.deliver(await reports.texts(session_id))

    assert (await reports.complain(personal, robin, session_id)).status_code == 200
    foreign = await reports.complain(await reports.personal(boris), boris, session_id)
    assert answer(foreign) == (404, "REPORT_NOT_FOUND")
    assert (await reports.complain(personal, boris, session_id)).status_code == 404
    for comment in ("", "   ", "x" * 2001, "a\x00b"):
        assert (await reports.complain(personal, robin, session_id, comment)).status_code == 422
