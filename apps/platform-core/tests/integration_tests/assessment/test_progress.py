from dataclasses import asdict
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine, event

from platform_core.assessment.public import AssessmentStatus, SessionScores, find_session_scores
from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.application.catalogue import LoadCatalogue
from platform_core.training.domain.session import SessionStatus
from tests.integration_tests.assessment.conftest import ADEQUATE, JOB_DRAFT, STRONG, WEAK, Reports, completed
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.conftest import content
from tests.integration_tests.training.test_interview_drafts import begin, drafted

TOPIC = "data_structures"


async def read(workspace_id: str, by: Session) -> httpx.Response:
    return await by.request("GET", f"/workspaces/{workspace_id}/training-progress")


async def progress(workspace_id: str, by: Session) -> list[dict[str, Any]]:
    response = await read(workspace_id, by)
    assert response.status_code == 200, response.text
    topics: list[dict[str, Any]] = response.json()["topics"]
    return topics


async def topic(workspace_id: str, by: Session, topic_id: str = TOPIC) -> dict[str, Any]:
    [found] = [item for item in await progress(workspace_id, by) if item["topic_id"] == topic_id]
    return found


async def end(reports: Reports, session_id: str, **result: Any) -> str:
    """Store the scores and end the interview a minute after the previous one."""
    reports.wait(minutes=1)
    await reports.score(session_id, **result)
    await reports.deliver_end(session_id)
    return session_id


async def train(reports: Reports, person: Session, workspace_id: str | None = None, **result: Any) -> str:
    return await end(reports, await reports.interview(person, workspace_id), **result)


async def test_two_interviews_show_both_verdicts_and_the_change(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    first = await train(reports, robin, levels=WEAK)
    second = await train(reports, robin, levels=STRONG, assisted=True)

    topics = await progress(personal, robin)

    assert len(topics) == 5
    for found in topics:
        assert (found["change"], found["is_recurring_weakness"]) == ("improved", False)
        assert found["results"][0]["finished_at"] < found["results"][1]["finished_at"]
        assert [
            (item["session_id"], item["verdict"], item["is_assisted"], item["is_report_partial"], item["level"])
            for item in found["results"]
        ] == [(first, "weak", False, False, "junior"), (second, "strong", True, False, "junior")]


async def test_one_interview_shows_no_change(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    assert await progress(personal, robin) == []

    await train(reports, robin, levels=WEAK)

    for found in await progress(personal, robin):
        assert (found["change"], found["is_recurring_weakness"], len(found["results"])) == (None, False, 1)


async def test_topic_that_stays_weak_is_marked(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await train(reports, robin, levels=WEAK)
    await train(reports, robin, levels={TOPIC: WEAK, "testing": ADEQUATE})

    weak, better = await topic(personal, robin), await topic(personal, robin, "testing")
    assert (weak["is_recurring_weakness"], weak["change"]) == (True, "unchanged")
    assert (better["is_recurring_weakness"], better["change"]) == (False, "improved")


async def test_partial_report_is_marked(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await train(reports, robin, levels=ADEQUATE)
    session_id = await train(reports, robin, levels={"testing": STRONG})
    assert (await reports.assessment(session_id)).is_partial

    assessed, missed = await topic(personal, robin, "testing"), await topic(personal, robin)

    for found in (assessed, missed):
        assert [item["is_report_partial"] for item in found["results"]] == [False, True]
    assert assessed["change"] == "improved"
    assert ([item["verdict"] for item in missed["results"]], missed["change"]) == (["adequate", "not_assessed"], None)


async def test_personal_and_corporate_results_are_separate(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    robin = await reports.join(acme, owner, "robin")
    boris = await reports.join(acme, owner, "boris", "admin")
    personal = await reports.personal(robin)
    sessions = {personal: await train(reports, robin, levels=WEAK)}
    sessions[acme] = await train(reports, robin, acme, levels=STRONG)

    for workspace_id, session_id in sessions.items():
        found = await topic(workspace_id, robin)
        assert ([item["session_id"] for item in found["results"]], found["change"]) == ([session_id], None)
    for person in (owner, boris):
        assert await progress(acme, person) == []
        assert (await read(personal, person)).status_code == 404
    assert (await read(acme, await reports.person("stranger"))).status_code == 404


async def test_next_version_of_a_system_template_continues_its_topics(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await train(reports, robin, levels=WEAK)
    old_version = await reports.system_version(personal, robin)
    files = [item.model_copy(update={"version": item.version + 1}) for item in read_catalogue()]
    await LoadCatalogue(reports.unit_of_work, lambda: files)()
    assert await reports.system_version(personal, robin) != old_version

    await train(reports, robin, levels=STRONG)

    found = await topic(personal, robin)
    assert (found["change"], len(found["results"])) == ("improved", 2)


async def test_templates_of_an_organization_share_no_topics(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    template_id = await reports.create(acme, owner)
    first = (await reports.publish(acme, owner, template_id))["id"]
    other = await reports.own_version(acme, owner, title="Analytics")
    renamed = content()
    renamed["template"]["topics"][0]["skill"] = "SQL and plans"
    path = f"/workspaces/{acme}/training-templates/{template_id}/draft"
    saved = await owner.request("PUT", path, json=renamed)
    assert saved.status_code == 200, saved.text
    second = (await reports.publish(acme, owner, template_id))["id"]

    for version_id, level in ((first, WEAK), (other, WEAK), (second, STRONG)):
        await end(reports, await reports.started(acme, owner, version_id), levels=level)

    changed, single = await progress(acme, owner)
    assert (changed["template_id"], changed["topic_id"], changed["title"]) == (template_id, "sql", "SQL and plans")
    assert (changed["change"], len(changed["results"])) == ("improved", 2)
    assert single["template_id"] not in (None, template_id)
    assert (single["topic_id"], single["title"], single["change"]) == ("sql", "SQL", None)


async def test_topic_of_a_pasted_text_matches_nothing(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    version = await reports.system_version(personal, robin)
    session_id = await reports.started(personal, robin, version, level="senior", language="en")
    await end(reports, session_id, levels=WEAK)
    for _ in range(2):
        started = await begin(robin, personal, await drafted(robin, personal))
        assert started.status_code == 201, started.text
        await end(reports, started.json()["id"], levels=WEAK)

    title = JOB_DRAFT["topics"][0]["skill"]
    found = [item for item in await progress(personal, robin) if item["title"] == title]

    assert [item["template_id"] is None for item in found] == [True, True, False]
    assert len({item["topic_id"] for item in found}) == 3
    for item in found:
        assert (len(item["results"]), item["change"], item["is_recurring_weakness"]) == (1, None, False)


async def test_only_a_finished_interview_with_scores_counts(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    scored = await reports.report(robin)
    assert await progress(personal, robin) == []
    await reports.deliver_end(scored)
    expected = await progress(personal, robin)
    assert len(expected) == 5

    unassessed = await reports.interview(robin)
    assert await progress(personal, robin) == expected
    await reports.deliver_end(unassessed)
    assert await progress(personal, robin) == expected
    await reports.deliver(completed(unassessed))
    assert await progress(personal, robin) == expected
    await reports.conduct(unassessed, {})
    assert await reports.collect()
    assert (await reports.assessment(unassessed)).status == "not_assessed"
    assert await progress(personal, robin) == expected

    await reports.report_finish(await reports.interview(robin), SessionStatus.FAILED)
    assert await progress(personal, robin) == expected


async def test_verdicts_outlive_the_texts_of_the_report(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await train(reports, robin, levels=WEAK, assisted=True)
    assert (await topic(personal, robin))["results"][0]["is_assisted"]

    await reports.query("DELETE FROM assessment_details")

    [result] = (await topic(personal, robin))["results"]
    assert (result["verdict"], result["is_assisted"]) == ("weak", False)


async def test_number_of_queries_does_not_depend_on_the_interviews(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    statements: list[str] = []

    def record(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    counts = []
    for number in range(1, 4):
        await train(reports, robin)
        statements.clear()
        # The application has an engine of its own, so the listener covers every engine.
        event.listen(Engine, "before_cursor_execute", record)
        try:
            assert len((await topic(personal, robin))["results"]) == number
        finally:
            event.remove(Engine, "before_cursor_execute", record)
        counts.append(len(statements))

    assert counts[0] == counts[1] == counts[2] > 0


async def test_other_modules_read_the_scores_without_an_owner(reports: Reports) -> None:
    robin, alice = await reports.person("robin"), await reports.person("alice")
    first = await train(reports, robin, levels=ADEQUATE)
    second = await train(reports, alice, levels={"testing": WEAK})
    waiting = await reports.interview(robin)
    await reports.deliver(completed(waiting))
    without_report = await reports.interview(alice)

    async def find(*session_ids: str) -> dict[UUID, SessionScores]:
        async with reports.reports_unit_of_work() as uow:
            return await find_session_scores([UUID(item) for item in session_ids], uow)

    found = await find(first, second, waiting, without_report, str(uuid4()))

    assert found.keys() == {UUID(first), UUID(second), UUID(waiting)}
    full, partial, empty = found[UUID(first)], found[UUID(second)], found[UUID(waiting)]
    assert (full.status, full.overall_score, full.is_partial) == (AssessmentStatus.GENERATING, 50, False)
    assert {item.verdict for item in full.topics} == {"adequate"}
    assert (partial.overall_score, partial.is_partial) == (None, True)
    assert {item.topic_id: item.verdict for item in partial.topics}["testing"] == "weak"
    assert empty == SessionScores(status=AssessmentStatus.COLLECTING, overall_score=None, is_partial=None, topics=())
    assert asdict(full).keys() == {"status", "overall_score", "is_partial", "topics"}
    assert all(item.keys() == {"topic_id", "title", "verdict"} for item in asdict(full)["topics"])
    assert await find() == {}
