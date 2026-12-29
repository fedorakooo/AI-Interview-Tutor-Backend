from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine, event

from platform_core.training.domain.session import SessionStatus
from tests.integration_tests.assessment.conftest import ADEQUATE, WEAK, Reports, completed
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.test_sessions import CHOICE

DETAILS = ("", "/report", "/transcript", "/report-feedback")


async def read(workspace_id: str, by: Session, session_id: str = "", part: str = "", **params: Any) -> httpx.Response:
    path = f"/workspaces/{workspace_id}/interview-sessions"
    return await by.request("GET", f"{path}/{session_id}{part}" if session_id else path, params=params)


async def body(workspace_id: str, by: Session, session_id: str = "", part: str = "", **params: Any) -> Any:
    response = await read(workspace_id, by, session_id, part, **params)
    assert response.status_code == 200, response.text
    return response.json()


def answer(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def add_finished(reports: Reports, person: Session, count: int, workspace_id: str | None = None) -> list[str]:
    """Return the ids, the newest first. The clock of the application is real, so the times are set afterwards."""
    found = []
    for number in range(count):
        session_id = await reports.interview(person, workspace_id)
        await reports.deliver_end(session_id)
        await reports.query(
            "UPDATE interview_sessions SET created_at = :moment WHERE id = :id",
            moment=reports.now - timedelta(days=1) + timedelta(minutes=number),
            id=UUID(session_id),
        )
        found.append(session_id)
    return found[::-1]


async def allow_many_interviews(reports: Reports, workspace_id: str) -> None:
    await reports.query(
        "UPDATE subscriptions SET plan = 'pro', period_start = now(), period_end = now() + interval '30 days'"
        " WHERE workspace_id = :id",
        id=UUID(workspace_id),
    )


async def test_new_interview_during_the_paging_makes_neither_gaps_nor_repeats(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await allow_many_interviews(reports, personal)
    old = await add_finished(reports, robin, 5)

    first = await body(personal, robin, limit=2)
    newest = await reports.interview(robin)
    second = await body(personal, robin, limit=2, cursor=first["next_cursor"])
    third = await body(personal, robin, limit=2, cursor=second["next_cursor"])

    assert [item["id"] for page in (first, second, third) for item in page["interviews"]] == old
    assert third["next_cursor"] is None
    assert (await body(personal, robin, limit=1))["interviews"][0]["id"] == newest


async def test_interviews_of_one_moment_are_all_listed(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await allow_many_interviews(reports, personal)
    expected = await add_finished(reports, robin, 3)
    await reports.query("UPDATE interview_sessions SET created_at = now()")

    found, cursor = [], None
    while True:
        page = await body(personal, robin, limit=1, **({"cursor": cursor} if cursor else {}))
        found += [item["id"] for item in page["interviews"]]
        if (cursor := page["next_cursor"]) is None:
            break

    assert sorted(found) == sorted(expected)


async def test_wrong_cursor_is_refused(reports: Reports) -> None:
    robin = await reports.person("robin")

    assert answer(await read(await reports.personal(robin), robin, cursor="wrong")) == (422, "CURSOR_INVALID")


async def test_number_of_queries_does_not_depend_on_the_page(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await allow_many_interviews(reports, personal)
    await add_finished(reports, robin, 4)
    statements: list[str] = []

    def record(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    counts = []
    # The application has an engine of its own, so the listener covers every engine.
    event.listen(Engine, "before_cursor_execute", record)
    try:
        for limit in (1, 4):
            statements.clear()
            assert len((await body(personal, robin, limit=limit))["interviews"]) == limit
            counts.append(len(statements))
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    assert counts[0] == counts[1] > 0


async def test_report_and_transcript_of_a_finished_interview(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await reports.finished_report(robin, levels=ADEQUATE, assisted=True)
    await reports.deliver_end(session_id)

    card = await body(personal, robin, session_id)
    assert (card["status"], card["level"], card["language"]) == ("completed", "junior", "ru")
    assert card["report"] == {"status": "ready", "overall_score": 50, "is_partial": False}
    assert (await body(personal, robin))["interviews"] == [card]

    response = await read(personal, robin, session_id, "/report")
    report = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert (report["status"], report["overall_score"], report["summary"]) == ("ready", 50, "A clear summary.")
    messages = (await body(personal, robin, session_id, "/transcript"))["messages"]
    texts = {item["seq"]: item["text"] for item in messages}
    assert [item["seq"] for item in messages] == sorted(texts)
    for topic in report["topics"]:
        assert (topic["verdict"], topic["is_assisted"]) == ("adequate", True)
        assert (topic["explanation"], topic["improvement"]) == ("A clear explanation.", "Read more.")
        assert all(quote in texts[item["answer_seq"]] for item in topic["answers"] for quote in item["quotes"])
    assert any(topic["missed"] for topic in report["topics"])
    # The notes of the evaluator are for the worker, not for the person.
    assert "A fair answer." not in response.text


async def test_every_state_of_a_report_is_explicit(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await reports.interview(robin)
    assert (await body(personal, robin, session_id))["report"] is None
    assert answer(await read(personal, robin, session_id, "/report")) == (404, "REPORT_NOT_FOUND")
    assert answer(await read(personal, robin, session_id, "/transcript")) == (409, "TRANSCRIPT_NOT_READY")

    await reports.conduct(session_id, WEAK)
    await reports.deliver(completed(session_id))
    report = await body(personal, robin, session_id, "/report")
    assert (report["status"], report["topics"], report["summary"]) == ("collecting", [], None)

    assert await reports.collect()
    report = await body(personal, robin, session_id, "/report")
    assert (report["status"], report["overall_score"]) == ("generating", 0)
    assert {topic["explanation"] for topic in report["topics"]} == {None}
    assert report["summary"]

    await reports.query("DELETE FROM assessment_details")
    report = await body(personal, robin, session_id, "/report")
    assert (report["overall_score"], report["summary"]) == (0, None)
    assert [topic["answers"] for topic in report["topics"]] == [[]] * len(report["topics"])


async def test_failed_interview_has_no_transcript(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.interview(robin)
    await reports.report_finish(session_id, SessionStatus.FAILED)

    response = await read(await reports.personal(robin), robin, session_id, "/transcript")

    assert answer(response) == (409, "TRANSCRIPT_NOT_READY")


async def test_runtime_that_is_down_hides_only_the_transcript(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await reports.finished_report(robin)
    await reports.deliver_end(session_id)
    reports.runtime.is_down = True

    assert answer(await read(personal, robin, session_id, "/transcript")) == (503, "TRANSCRIPT_UNAVAILABLE")
    assert (await body(personal, robin, session_id, "/report"))["status"] == "ready"
    assert len((await body(personal, robin))["interviews"]) == 1


async def test_foreign_interview_looks_missing_everywhere(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    boris = await reports.join(acme, owner, "boris", "admin")
    robin = await reports.join(acme, owner, "robin")
    session_id = await reports.finished_report(robin, acme)
    await reports.deliver_end(session_id)
    assert (await reports.complain(acme, robin, session_id)).status_code == 200
    reports.runtime.requests.clear()

    for part in DETAILS:
        assert (await read(acme, robin, session_id, part)).status_code == 200
    own_requests = len(reports.runtime.requests)
    for person in (owner, boris):
        assert (await body(acme, person))["interviews"] == []
        for part in DETAILS:
            assert (await read(acme, person, session_id, part)).status_code == 404
    stranger = await reports.person("stranger")
    for part in DETAILS:
        assert (await read(acme, stranger, session_id, part)).status_code == 404
        assert (await read(acme, robin, str(uuid4()), part)).status_code == 404
    assert (await read(acme, stranger)).status_code == 404
    assert len(reports.runtime.requests) == own_requests


async def test_personal_and_organization_histories_are_separate(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    robin = await reports.join(acme, owner, "robin")
    personal = await reports.personal(robin)
    sessions = {personal: await reports.finished_report(robin), acme: await reports.finished_report(robin, acme)}
    for session_id in sessions.values():
        await reports.deliver_end(session_id)

    for workspace_id, other_id in ((personal, acme), (acme, personal)):
        assert [item["id"] for item in (await body(workspace_id, robin))["interviews"]] == [sessions[workspace_id]]
        for part in DETAILS:
            assert (await read(workspace_id, robin, sessions[other_id], part)).status_code == 404


async def test_person_reads_the_own_complaint(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await reports.finished_report(robin)
    missing = await read(personal, robin, session_id, "/report-feedback")
    assert answer(missing) == (404, "REPORT_FEEDBACK_NOT_FOUND")

    saved = (await reports.complain(personal, robin, session_id, transcript_access_granted=True)).json()

    assert await body(personal, robin, session_id, "/report-feedback") == saved


async def test_used_trial_does_not_renew_and_its_reports_stay_available(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    version = await reports.system_version(personal, robin)
    done = []
    for _ in range(3):
        session_id = await reports.finished_report(robin)
        await reports.report_start(session_id, reports.now)
        await reports.deliver_end(session_id)
        done.append(session_id)
    assert await reports.counters(personal) == (3, 0)

    refused = await reports.start(personal, robin, version, **CHOICE)
    assert answer(refused) == (409, "USAGE_LIMIT_EXCEEDED")
    # A year later there is still no other trial.
    year = "interval '1 year'"
    await reports.query(f"UPDATE subscriptions SET period_start = period_start - {year}")
    await reports.query(f"UPDATE usage_periods SET starts_at = starts_at - {year}")
    await reports.query(f"UPDATE interview_sessions SET created_at = created_at - {year}")
    refused = await reports.start(personal, robin, version, **CHOICE)
    assert answer(refused) == (409, "USAGE_LIMIT_EXCEEDED")
    assert await reports.counters(personal) == (3, 0)

    listed = (await body(personal, robin))["interviews"]
    assert {item["id"] for item in listed} == set(done)
    assert {(item["report"]["status"], item["report"]["overall_score"]) for item in listed} == {("ready", 100)}
    for session_id in done:
        report = await body(personal, robin, session_id, "/report")
        assert (report["overall_score"], report["summary"]) == (100, "A clear summary.")
        assert (await body(personal, robin, session_id, "/transcript"))["messages"]
