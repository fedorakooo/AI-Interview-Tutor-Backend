"""The profile of the skills: what a finished report changes in it, who reads it and how it disappears."""

import asyncio
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config

from platform_core.assessment.public import InterviewReportReady, InterviewReportReadyPayload
from platform_core.knowledge.unit_of_work import KnowledgeUnitOfWork
from tests.integration_tests.assessment.conftest import ADEQUATE, STRONG, WEAK, Reports
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.conftest import content

DATA_STRUCTURES = "python.data_structures"


async def read(workspace_id: str, by: Session) -> httpx.Response:
    return await by.request("GET", f"/workspaces/{workspace_id}/knowledge-profile")


async def skills(workspace_id: str, by: Session) -> dict[str, dict[str, Any]]:
    response = await read(workspace_id, by)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return {item["key"]: item for item in response.json()["skills"]}


async def train(reports: Reports, person: Session, workspace_id: str | None = None, **result: Any) -> str:
    """Finish an interview a minute after the previous one."""
    reports.wait(minutes=1)
    session_id = await reports.finished_report(person, workspace_id, **result)
    await reports.deliver_end(session_id)
    return session_id


async def rows(reports: Reports) -> tuple[int, int]:
    [row] = await reports.query("SELECT (SELECT count(*) FROM skills), (SELECT count(*) FROM skill_evidence)")
    return row[0], row[1]


async def profiles(reports: Reports) -> set[tuple[str, UUID]]:
    found = await reports.query("SELECT workspace_id::text, user_id FROM knowledge_profiles")
    return {(row.workspace_id, row.user_id) for row in found}


async def self_trainings(reports: Reports) -> tuple[Session, str]:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    return owner, acme


async def test_report_shows_level_change_evidence_and_gaps(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    assert await skills(personal, robin) == {}

    first = await train(reports, robin, levels=WEAK)
    found = await skills(personal, robin)
    assert len(found) == 5
    assert {(item["level"], item["score"], item["change"], item["gap"]) for item in found.values()} == {
        ("weak", 0, None, "weak")
    }
    second = await train(reports, robin, levels={"data_structures": STRONG})

    skill = (await skills(personal, robin))[DATA_STRUCTURES]
    assert (skill["level"], skill["score"], skill["change"], skill["gap"]) == ("adequate", 50, "improved", None)
    assert [
        (item["session_id"], item["result"], item["is_assisted"], item["source"], item["interview_level"])
        for item in skill["evidence"]
    ] == [(first, "weak", False, "system_template", "junior"), (second, "strong", False, "system_template", "junior")]
    assert skill["checked_at"] == skill["evidence"][1]["checked_at"]


async def test_repeated_event_changes_nothing(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await train(reports, robin, levels=WEAK)
    session_id = await train(reports, robin, levels=STRONG)
    before = (await read(personal, robin)).content

    for _ in range(2):
        await reports.record_profile(session_id)

    assert (await read(personal, robin)).content == before
    assert await rows(reports) == (5, 10)


async def test_full_recompute_gives_the_same_profile(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    sessions = [
        await train(reports, robin, levels=WEAK),
        await train(reports, robin, levels=STRONG, assisted=True),
        await train(reports, robin, levels=ADEQUATE),
    ]
    before = (await read(personal, robin)).content

    await reports.query("TRUNCATE knowledge_profiles CASCADE")
    assert await skills(personal, robin) == {}
    for session_id in reversed(sessions):
        await reports.record_profile(session_id)

    assert (await read(personal, robin)).content == before


async def test_new_version_of_the_algorithm_updates_the_skill(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await train(reports, robin, levels=STRONG)
    await reports.query("UPDATE assessments SET algorithm_version = 'scoring-next'")
    await reports.query("UPDATE assessment_topics SET verdict = 'weak' WHERE topic_id = 'data_structures'")

    await reports.record_profile(session_id)

    found = await skills(personal, robin)
    assert (found[DATA_STRUCTURES]["level"], found["python.testing"]["level"]) == ("weak", "strong")
    [row] = await reports.query("SELECT DISTINCT algorithm_version FROM skill_evidence")
    assert row.algorithm_version == "scoring-next"


async def test_hint_weighs_less_than_an_independent_answer(reports: Reports) -> None:
    alice, robin = await reports.person("alice"), await reports.person("robin")
    for person, assisted in ((alice, False), (robin, True)):
        await train(reports, person, levels=WEAK)
        await train(reports, person, levels=STRONG, assisted=assisted)

    independent = (await skills(await reports.personal(alice), alice))[DATA_STRUCTURES]
    hinted = (await skills(await reports.personal(robin), robin))[DATA_STRUCTURES]

    assert (independent["score"], hinted["score"]) == (50, 33)
    assert hinted["evidence"][1]["is_assisted"]


async def test_reading_material_does_not_raise_the_level(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await train(reports, robin, levels=WEAK)
    before = await skills(personal, robin)

    opened = await robin.request("GET", f"/workspaces/{personal}/interview-sessions/{session_id}/sources")
    preference = await robin.request("PUT", "/users/me/source-preferences", json={"preferred_format": "book"})

    assert (opened.status_code, preference.status_code) == (200, 200)
    assert await skills(personal, robin) == before


async def test_synonyms_of_templates_are_one_skill(reports: Reports) -> None:
    owner, acme = await self_trainings(reports)
    for name, topic_id in (("Postgres", "db"), ("PostgreSQL", "database")):
        topic = {**content()["template"]["topics"][0], "id": topic_id, "skill": name}
        version = await reports.own_version(acme, owner, topics=[topic], custom_questions=[])
        reports.wait(minutes=1)
        session_id = await reports.started(acme, owner, version)
        await reports.score(session_id)
        await reports.record_profile(session_id)
        await reports.deliver_end(session_id)

    [skill] = (await skills(acme, owner)).values()

    assert (skill["key"], skill["name"]) == ("postgresql", "PostgreSQL")
    assert [(item["title"], item["source"]) for item in skill["evidence"]] == [
        ("Postgres", "organization_template"),
        ("PostgreSQL", "organization_template"),
    ]


async def test_personal_and_corporate_profiles_are_independent(reports: Reports) -> None:
    owner, acme = await self_trainings(reports)
    personal = await reports.personal(owner)
    await train(reports, owner, personal, levels=WEAK)
    before = (await read(personal, owner)).content
    assert await skills(acme, owner) == {}

    await train(reports, owner, acme, levels=STRONG)

    assert (await read(personal, owner)).content == before
    assert {item["level"] for item in (await skills(acme, owner)).values()} == {"strong"}


async def test_administrator_and_stranger_do_not_see_the_profile_of_a_member(reports: Reports) -> None:
    owner, acme = await self_trainings(reports)
    robin = await reports.join(acme, owner, "robin")
    await train(reports, robin, acme, levels=WEAK)
    assert len(await skills(acme, robin)) == 5

    assert await skills(acme, owner) == {}
    asked = await owner.request("GET", f"/workspaces/{acme}/knowledge-profile?user_id={robin.user_id}")
    assert asked.json() == {"skills": []}
    assert (await read(await reports.personal(robin), owner)).status_code == 404


async def test_deleted_interview_takes_its_evidence_and_skills_away(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    first = await train(reports, robin, levels=WEAK)
    second = await train(reports, robin, levels=STRONG)

    async def delete(session_id: str) -> None:
        response = await robin.request("DELETE", f"/workspaces/{personal}/interview-sessions/{session_id}")
        assert response.status_code == 204, response.text

    await delete(first)
    assert {item["score"] for item in (await skills(personal, robin)).values()} == {100}
    assert await rows(reports) == (5, 5)
    await delete(second)
    assert await skills(personal, robin) == {}
    assert await rows(reports) == (0, 0)


async def test_event_after_the_deletion_of_the_interview_is_ignored(reports: Reports) -> None:
    payload = InterviewReportReadyPayload(assessment_id=uuid4(), session_id=uuid4())
    await reports.deliver_report(InterviewReportReady(payload=payload))
    assert await reports.query("SELECT 1 FROM knowledge_profiles") == []


async def test_retention_of_the_organization_applies_to_the_evidence(reports: Reports) -> None:
    owner, acme = await self_trainings(reports)
    await train(reports, owner, acme, levels=WEAK)
    await train(reports, owner, levels=STRONG)
    reports.wait(days=366)

    await reports.apply_retention()

    assert await skills(acme, owner) == {}
    assert len(await skills(await reports.personal(owner), owner)) == 5
    assert await rows(reports) == (5, 5)


async def test_profile_of_a_former_member_goes_with_the_last_interview(reports: Reports) -> None:
    """The application itself has the step, and it runs after the one that deletes the interviews."""
    owner, acme = await self_trainings(reports)
    robin = await reports.join(acme, owner, "robin")
    old = await train(reports, robin, acme)
    await train(reports, owner, acme)
    await train(reports, robin)
    assert (await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")).status_code == 204
    transport: Any = reports.identity.client._transport
    [retention] = transport.app.state.container.retention_tasks

    await retention._step()
    assert len(await profiles(reports)) == 3
    await reports.query(
        "UPDATE interview_sessions SET finished_at = finished_at - interval '366 days' WHERE id = :id", id=UUID(old)
    )
    await retention._step()
    assert await profiles(reports) == {
        (acme, owner.user_id),
        (await reports.personal(robin), robin.user_id),
    }


async def prepare_empty_profile(reports: Reports) -> tuple[str, InterviewReportReady]:
    """Return the workspace of a profile without skills and the event that fills it again."""
    owner, acme = await self_trainings(reports)
    session_id = await train(reports, owner, acme)
    await reports.query("DELETE FROM skill_evidence")
    assert (len(await profiles(reports)), await rows(reports)) == (1, (0, 0))
    assessment = await reports.assessment(session_id)
    payload = InterviewReportReadyPayload(assessment_id=assessment.id, session_id=UUID(session_id))
    return acme, InterviewReportReady(payload=payload)


async def test_retention_skips_the_profile_of_a_report_that_is_being_recorded(reports: Reports) -> None:
    """It does not wait, because two transactions that wait for each other would end with a deadlock."""
    acme, event = await prepare_empty_profile(reports)
    async with reports.reports_unit_of_work() as recording:
        await reports.record_report.record(event, recording)
        async with asyncio.timeout(5), KnowledgeUnitOfWork(reports.session_factory) as retention:
            await retention.profiles.delete_empty(UUID(acme))
    assert (len(await profiles(reports)), await rows(reports)) == (1, (5, 5))


async def test_report_creates_the_profile_again_after_a_parallel_deletion(reports: Reports) -> None:
    acme, event = await prepare_empty_profile(reports)

    async def record() -> None:
        async with reports.reports_unit_of_work() as uow:
            await reports.record_report.record(event, uow)

    async with KnowledgeUnitOfWork(reports.session_factory) as retention:
        await retention.profiles.delete_empty(UUID(acme))
        recording = asyncio.create_task(record())
        done, _ = await asyncio.wait([recording], timeout=0.5)
        assert not done
    async with asyncio.timeout(5):
        await recording
    assert (len(await profiles(reports)), await rows(reports)) == (1, (5, 5))


async def test_deleted_account_leaves_no_profile_in_an_organization(reports: Reports) -> None:
    owner, acme = await self_trainings(reports)
    robin = await reports.join(acme, owner, "robin")
    session_id = await train(reports, robin, acme)
    await train(reports, robin)
    await reports.delete_account(robin)

    assert await reports.query("SELECT 1 FROM knowledge_profiles") == []
    assert await rows(reports) == (0, 0)
    # The organization keeps the scores without the person, and a late event does not bring the profile back.
    await reports.record_profile(session_id)
    assert await reports.query("SELECT 1 FROM knowledge_profiles") == []


async def test_closed_organization_leaves_no_profile(reports: Reports) -> None:
    owner, acme = await self_trainings(reports)
    await train(reports, owner, acme)
    assert await rows(reports) == (5, 5)
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204

    reports.wait(days=366)
    await reports.apply_retention()

    assert await rows(reports) == (0, 0)


@pytest.mark.parametrize("assisted", [False, True])
async def test_old_reports_are_replayed_by_the_migration(
    reports: Reports, alembic_config: Config, assisted: bool
) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    await train(reports, robin, levels=WEAK)
    await train(reports, robin, levels=STRONG, assisted=assisted)
    before = (await read(personal, robin)).content

    await asyncio.to_thread(command.downgrade, alembic_config, "d0f2a4b6c8e1")
    await asyncio.to_thread(command.upgrade, alembic_config, "head")
    assert await skills(personal, robin) == {}
    queue = reports.settings.rabbitmq.knowledge_profiles_queue_name
    waiting = await reports.query(
        "SELECT exchange, message_id, body FROM outbox_messages WHERE routing_key = :queue ORDER BY id", queue=queue
    )
    assert [item.exchange for item in waiting] == ["", ""]
    for item in waiting:
        event = InterviewReportReady.model_validate(item.body)
        assert event.event_id == item.message_id
        await reports.deliver_report(event)

    assert (await read(personal, robin)).content == before
