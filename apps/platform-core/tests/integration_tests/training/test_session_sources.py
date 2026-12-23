"""What another module can learn about the interviews that it started, and about those that people started alone."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from platform_core.billing.public import IInterviewUsage, ReservationStatus
from platform_core.training.public import (
    ActiveSessionError,
    CreatedSession,
    IdempotencyConflictError,
    NewInterviewSession,
    SessionSource,
    SessionStatus,
    TemplateArchivedError,
    count_self_trainings,
    find_sessions_by_source,
    get_session_details,
)
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.conftest import LATE, Interviews

KIND = "paid_module.reason"


class RefusedError(Exception): ...


async def refuse() -> None:
    raise RefusedError()


async def create(
    interviews: Interviews, workspace_id: str, person: Session, version_id: str, source_id: UUID, key: str = "key"
) -> CreatedSession:
    async with interviews.unit_of_work() as uow:
        return await interviews.sessions.create(
            NewInterviewSession(
                workspace_id=UUID(workspace_id),
                user_id=person.user_id,
                idempotency_key=key,
                template_version_id=UUID(version_id),
                source=SessionSource(KIND, source_id),
            ),
            uow,
        )


async def test_source_sees_its_sessions_with_the_charge(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    robin = await interviews.join(acme, owner, "robin")
    version, source_id = await interviews.own_version(acme, owner), uuid4()
    [template] = await interviews.query(
        "SELECT template_id AS id FROM training_template_versions WHERE id = :id", id=UUID(version)
    )

    async def found() -> list[tuple[SessionStatus, ReservationStatus | None]]:
        async with interviews.unit_of_work() as uow:
            assert await find_sessions_by_source("other.reason", [source_id], uow) == []
            sessions = await find_sessions_by_source(KIND, [source_id, uuid4()], uow)
        assert {(item.source, item.user_id) for item in sessions} == {(SessionSource(KIND, source_id), robin.user_id)}
        assert {item.template_id for item in sessions} == {template.id}
        return [(item.status, item.charge) for item in sessions]

    first = str((await create(interviews, acme, robin, version, source_id, "1")).id)
    assert await found() == [(SessionStatus.CREATED, ReservationStatus.RESERVED)]
    await interviews.report_start(first, interviews.now)
    assert await found() == [(SessionStatus.IN_PROGRESS, ReservationStatus.SETTLED)]
    await interviews.report_finish(first, SessionStatus.ABANDONED)

    interviews.now += timedelta(minutes=1)
    failed = str((await create(interviews, acme, robin, version, source_id, "2")).id)
    await interviews.report_start(failed, interviews.now)
    await interviews.report_finish(failed, SessionStatus.FAILED)

    interviews.now += timedelta(minutes=1)
    await create(interviews, acme, robin, version, source_id, "3")
    interviews.now += LATE
    assert await interviews.expire() == 1
    assert await found() == [
        (SessionStatus.ABANDONED, ReservationStatus.SETTLED),
        (SessionStatus.FAILED, ReservationStatus.REFUNDED),
        (SessionStatus.EXPIRED, ReservationStatus.RELEASED),
    ]
    async with interviews.unit_of_work() as uow:
        details = await get_session_details(UUID(first), uow)
    assert details is not None and details.source == SessionSource(KIND, source_id)


async def test_end_of_a_session_is_announced_once_with_its_source(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    version, source_id = await interviews.own_version(acme, owner), uuid4()
    session_id = str((await create(interviews, acme, owner, version, source_id)).id)
    await interviews.report_start(session_id, interviews.now)
    for _ in range(2):
        await interviews.report_finish(session_id, SessionStatus.COMPLETED)

    rows = await interviews.query("SELECT body FROM outbox_messages WHERE routing_key = 'interview_session.ended'")
    assert [(row.body["workspace_id"], row.body["payload"]) for row in rows] == [
        (acme, {"session_id": session_id, "status": "completed", "source_kind": KIND, "source_id": str(source_id)})
    ]


async def test_own_refusal_applies_only_to_a_new_interview(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    version, source_id = await interviews.own_version(acme, owner), uuid4()

    async def create_checked(key: str, source_id: UUID = source_id) -> CreatedSession:
        async with interviews.unit_of_work() as uow:
            return await interviews.sessions.create(
                NewInterviewSession(
                    workspace_id=UUID(acme),
                    user_id=owner.user_id,
                    idempotency_key=key,
                    template_version_id=UUID(version),
                    source=SessionSource(KIND, source_id),
                ),
                uow,
                check_new=refuse,
            )

    with pytest.raises(RefusedError):
        await create_checked("first")
    assert await interviews.is_empty()

    created = await create(interviews, acme, owner, version, source_id, "first")
    repeated = await create_checked("first")
    assert (repeated.id, repeated.is_new) == (created.id, False)
    with pytest.raises(IdempotencyConflictError):
        await create_checked("first", uuid4())
    with pytest.raises(ActiveSessionError):
        await create_checked("second")


async def test_source_can_keep_its_promise_after_the_archive(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    version = await interviews.own_version(acme, owner)
    await interviews.query("UPDATE training_templates SET archived_at = now() WHERE workspace_id = :id", id=UUID(acme))

    with pytest.raises(TemplateArchivedError):
        await create(interviews, acme, owner, version, uuid4())
    async with interviews.unit_of_work() as uow:
        request = NewInterviewSession(
            workspace_id=UUID(acme),
            user_id=owner.user_id,
            idempotency_key="key",
            template_version_id=UUID(version),
            source=SessionSource(KIND, uuid4()),
            accept_archived=True,
        )
        assert (await interviews.sessions.create(request, uow)).is_new


async def test_only_started_interviews_without_a_source_are_self_trainings(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme, other = await interviews.organization(owner), await interviews.organization(owner, "Other")
    for workspace_id in (acme, other):
        await interviews.allow_self_training(workspace_id, owner)
    robin = await interviews.join(acme, owner, "robin")
    version, foreign = await interviews.own_version(acme, owner), await interviews.own_version(other, owner)

    for outcome in (SessionStatus.COMPLETED, SessionStatus.ABANDONED, SessionStatus.FAILED):
        session_id = await interviews.started(acme, robin, version)
        await interviews.report_start(session_id, interviews.now)
        await interviews.report_finish(session_id, outcome)
    with_source = str((await create(interviews, acme, robin, version, uuid4())).id)
    await interviews.report_start(with_source, interviews.now)
    await interviews.report_finish(with_source, SessionStatus.COMPLETED)
    # Neither an interview that has not started nor one of another organization counts.
    await interviews.started(acme, robin, version)
    elsewhere = await interviews.started(other, owner, foreign)
    await interviews.report_start(elsewhere, interviews.now)

    async with interviews.unit_of_work() as uow:
        counts = await count_self_trainings(UUID(acme), [robin.user_id, owner.user_id], uow)
    assert counts == {robin.user_id: 2, owner.user_id: 0}


async def test_remaining_interviews_exclude_the_used_and_the_held_ones(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner, seats=1)
    without_plan = await interviews.organization(owner, "Other", seats=None)
    version = await interviews.own_version(acme, owner)
    usage: IInterviewUsage = interviews.usage

    async def count(workspace_id: str) -> int:
        async with interviews.unit_of_work() as uow:
            return await usage.count_available(UUID(workspace_id), uow)

    assert (await count(acme), await count(without_plan)) == (20, 0)
    session_id = str((await create(interviews, acme, owner, version, uuid4())).id)
    assert await count(acme) == 19
    await interviews.report_start(session_id, interviews.now)
    assert await count(acme) == 19
    await interviews.report_finish(session_id, SessionStatus.FAILED)
    assert await count(acme) == 20
