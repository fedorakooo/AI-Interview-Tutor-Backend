import inspect
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from jwt_handler.handlers import InterviewSessionTokenVerifier
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE, InterviewContext, TrainingTemplateSnapshot
from sqlalchemy.exc import IntegrityError

from platform_core.billing.application.interview_usage import InterviewUsage
from platform_core.platform.audit.log import SqlAlchemyAuditLog
from platform_core.training.adapters.session_repository import SessionRepository
from platform_core.training.domain.session import SessionStatus
from platform_core.training.public import NewInterviewSession, SelfTrainingDisabledError, SessionSource
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.conftest import LATE, TOKEN, Interviews, content

CHOICE = {"level": "junior", "language": "ru"}


def answer(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def prepare(interviews: Interviews, name: str = "robin") -> tuple[Session, str, str]:
    """Return a person, the personal workspace and the version of a system template."""
    person = await interviews.person(name)
    personal = await interviews.personal(person)
    return person, personal, await interviews.system_version(personal, person)


async def get_context(interviews: Interviews, session_id: str) -> InterviewContext:
    response = await interviews.context(session_id)
    assert response.status_code == 200, response.text
    return InterviewContext.model_validate_json(response.content)


async def test_session_without_a_cv_reserves_one_interview(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)

    response = await interviews.start(personal, robin, version, **CHOICE)

    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["status"], created["template_version_id"]) == ("created", version)
    window = datetime.fromisoformat(created["start_deadline"]) - datetime.fromisoformat(created["created_at"])
    assert window == timedelta(minutes=30)
    assert await interviews.counters(personal) == (0, 1)
    assert (await get_context(interviews, created["id"])).cv is None
    [record] = [row for row in await interviews.audit(personal) if row.action == "training.session_created"]
    assert (record.actor_user_id, str(record.target_id)) == (robin.user_id, created["id"])
    assert record.details == {"template_version_id": version, "with_cv": False, "source_kind": None}


@pytest.mark.parametrize(("level", "language"), [("junior", "ru"), ("senior", "en")])
async def test_chosen_level_and_language_reach_the_context(interviews: Interviews, level: str, language: str) -> None:
    robin, personal, version = await prepare(interviews)

    session_id = await interviews.started(personal, robin, version, level=level, language=language)

    context = await get_context(interviews, session_id)
    assert (str(context.session_id), str(context.workspace_id)) == (session_id, personal)
    assert isinstance(context.template, TrainingTemplateSnapshot)
    assert (context.level, context.language) == (level, language)
    assert (context.template.level, context.template.language) == (level, language)


async def test_system_template_needs_both_choices(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    incomplete: list[dict[str, str]] = [{}, {"level": "junior"}, {"language": "ru"}]

    for body in incomplete:
        refused = await interviews.start(personal, robin, version, **body)
        assert answer(refused) == (422, "TRAINING_TEMPLATE_CHOICE_REQUIRED")
    assert await interviews.is_empty()


async def test_template_of_an_organization_sets_the_level_and_the_language(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    version = await interviews.own_version(acme, owner)

    refused = await interviews.start(acme, robin, version, level="junior")
    assert answer(refused) == (422, "TRAINING_TEMPLATE_CHOICE_FIXED")
    context = await get_context(interviews, await interviews.started(acme, robin, version))
    assert (context.level, context.language) == ("middle", "en")


async def test_unknown_foreign_and_archived_versions_are_refused(interviews: Interviews) -> None:
    owner, robin = await interviews.person("alice"), await interviews.person("robin")
    acme, personal = await interviews.organization(owner), await interviews.personal(robin)
    await interviews.allow_self_training(acme, owner)
    template_id = await interviews.create(acme, owner)
    version = (await interviews.publish(acme, owner, template_id))["id"]

    for unknown in (version, str(uuid4())):
        refused = await interviews.start(personal, robin, unknown)
        assert answer(refused) == (404, "TRAINING_TEMPLATE_VERSION_NOT_FOUND")
    await owner.request("POST", f"/workspaces/{acme}/training-templates/{template_id}/archive")
    assert answer(await interviews.start(acme, owner, version)) == (409, "TRAINING_TEMPLATE_ARCHIVED")
    assert await interviews.is_empty()


async def test_cv_reaches_the_context_without_the_name(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    await interviews.accept(robin)
    cv_id = await interviews.add_cv(personal, robin)

    session_id = await interviews.started(personal, robin, version, cv_id=cv_id, **CHOICE)

    response = await interviews.context(session_id)
    assert response.json()["cv"] == {
        "specialization": "Backend developer",
        "skills": ["Python"],
        "experience": [{"role": "Developer", "company": "Northwind", "technologies": ["PostgreSQL"]}],
    }
    [row] = await interviews.query("SELECT context::text AS stored FROM interview_sessions")
    assert "Robin Vale" not in response.text + row.stored


@pytest.mark.parametrize("status", ["pending", "failed"])
async def test_cv_without_a_completed_analysis_is_refused(interviews: Interviews, status: str) -> None:
    robin, personal, version = await prepare(interviews)
    await interviews.accept(robin)
    cv_id = await interviews.add_cv(personal, robin, status)

    refused = await interviews.start(personal, robin, version, cv_id=cv_id, **CHOICE)

    assert answer(refused) == (409, "CV_NOT_READY")
    assert await interviews.is_empty()


async def test_foreign_cv_looks_missing(interviews: Interviews) -> None:
    owner, personal, version = await prepare(interviews, "alice")
    await interviews.accept(owner)
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    of_another_person = await interviews.add_cv(acme, robin)
    of_another_workspace = await interviews.add_cv(personal, owner)

    for cv_id in (of_another_person, of_another_workspace, str(uuid4())):
        refused = await interviews.start(acme, owner, version, cv_id=cv_id, **CHOICE)
        assert answer(refused) == (404, "CV_NOT_FOUND")
    assert await interviews.is_empty()


async def test_cv_needs_the_consent(interviews: Interviews) -> None:
    """The old upload route asks for none, and the interview sends the CV to the provider again."""
    robin, personal, version = await prepare(interviews)
    cv_id = await interviews.add_cv(personal, robin)

    refused = await interviews.start(personal, robin, version, cv_id=cv_id, **CHOICE)

    assert answer(refused) == (409, "CV_CONSENT_REQUIRED")
    assert await interviews.is_empty()


async def test_cv_follows_the_policy_of_the_template(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    await interviews.accept(owner)
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    with_cv = await interviews.own_version(acme, owner, cv_policy="required")
    without_cv = await interviews.own_version(acme, owner, cv_policy="none")
    cv_id = await interviews.add_cv(acme, owner)

    assert answer(await interviews.start(acme, owner, with_cv)) == (422, "INTERVIEW_CV_REQUIRED")
    refused = await interviews.start(acme, owner, without_cv, cv_id=cv_id)
    assert answer(refused) == (422, "INTERVIEW_CV_NOT_ACCEPTED")
    assert await interviews.is_empty()
    await interviews.started(acme, owner, with_cv, cv_id=cv_id)


async def test_later_changes_do_not_reach_the_context(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    await interviews.accept(owner)
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    template_id = await interviews.create(acme, owner)
    version = (await interviews.publish(acme, owner, template_id))["id"]
    cv_id = await interviews.add_cv(acme, owner)
    session_id = await interviews.started(acme, owner, version, cv_id=cv_id)
    before = (await interviews.context(session_id)).json()
    assert before["cv"] is not None

    path = f"/workspaces/{acme}/training-templates/{template_id}"
    changed = await owner.request("PUT", f"{path}/draft", json=content("Another title", question_count=6))
    assert changed.status_code == 200, changed.text
    await interviews.publish(acme, owner, template_id)
    await owner.request("POST", f"{path}/archive")
    assert (await owner.request("DELETE", f"/workspaces/{acme}/cvs/{cv_id}")).status_code == 204

    after = await interviews.context(session_id)
    assert (after.status_code, after.json()) == (200, before)


async def test_self_training_of_an_organization_can_be_off(interviews: Interviews) -> None:
    """The rule is about the workspace, so it applies to the owner too. A new organization starts with it off."""
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    robin = await interviews.join(acme, owner, "robin")
    version = await interviews.own_version(acme, owner)

    for person in (owner, robin):
        assert answer(await interviews.start(acme, person, version)) == (403, "SELF_TRAINING_DISABLED")
    assert await interviews.is_empty()
    await interviews.allow_self_training(acme, owner)
    await interviews.started(acme, robin, version)


async def test_another_module_starts_a_session_for_its_own_reason(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    robin = await interviews.join(acme, owner, "robin")
    version = await interviews.own_version(acme, owner)
    source = SessionSource("paid_module.reason", uuid4())

    def request(source: SessionSource | None) -> NewInterviewSession:
        return NewInterviewSession(
            workspace_id=UUID(acme),
            user_id=robin.user_id,
            idempotency_key="key",
            template_version_id=UUID(version),
            source=source,
        )

    with pytest.raises(SelfTrainingDisabledError):
        async with interviews.unit_of_work() as uow:
            await interviews.sessions.create(request(None), uow)
    async with interviews.unit_of_work() as uow:
        created = await interviews.sessions.create(request(source), uow)

    assert created.is_new
    [row] = await interviews.query("SELECT source_kind, source_id FROM interview_sessions")
    assert tuple(row) == (source.kind, source.id)
    assert await interviews.counters(acme) == (0, 1)
    # The person gets the token as for any other session.
    assert (await interviews.token(acme, robin, str(created.id))).status_code == 200


def failing(original: Callable[..., Any]) -> Callable[..., Any]:
    """Do the work of the method and then fail."""

    async def fail_later(*args: Any, **options: Any) -> None:
        await original(*args, **options)
        raise RuntimeError("stopped")

    def fail(*args: Any, **options: Any) -> None:
        original(*args, **options)
        raise RuntimeError("stopped")

    return fail_later if inspect.iscoroutinefunction(original) else fail


@pytest.mark.parametrize(
    ("owner", "method"), [(SessionRepository, "add"), (InterviewUsage, "reserve"), (SqlAlchemyAuditLog, "record")]
)
async def test_failure_leaves_neither_a_session_nor_a_reservation(
    interviews: Interviews, monkeypatch: pytest.MonkeyPatch, owner: type[Any], method: str
) -> None:
    robin, personal, version = await prepare(interviews)

    with monkeypatch.context() as patch:
        patch.setattr(owner, method, failing(getattr(owner, method)))
        with pytest.raises(RuntimeError, match="stopped"):
            await interviews.start(personal, robin, version, "key", **CHOICE)

    assert await interviews.is_empty()
    assert (await interviews.start(personal, robin, version, "key", **CHOICE)).status_code == 201


async def test_used_up_interviews_stop_a_new_session(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    for _ in range(3):
        session_id = await interviews.started(personal, robin, version, **CHOICE)
        await interviews.report_start(session_id, datetime.now(UTC))
        await interviews.report_finish(session_id, SessionStatus.COMPLETED)

    assert answer(await interviews.start(personal, robin, version, **CHOICE)) == (409, "USAGE_LIMIT_EXCEEDED")
    assert await interviews.counters(personal) == (3, 0)
    [row] = await interviews.query("SELECT count(*) AS sessions FROM interview_sessions")
    assert row.sessions == 3


async def test_trial_needs_a_verified_email(interviews: Interviews) -> None:
    robin = await interviews.person("robin", verified=False)
    personal = await interviews.personal(robin)
    version = await interviews.system_version(personal, robin)

    assert answer(await interviews.start(personal, robin, version, **CHOICE)) == (403, "EMAIL_NOT_VERIFIED")
    assert await interviews.is_empty()


async def test_repeated_key_returns_the_same_session(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)

    first = await interviews.start(personal, robin, version, "key", **CHOICE)
    second = await interviews.start(personal, robin, version, "key", **CHOICE)

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json() == second.json()
    assert await interviews.counters(personal) == (0, 1)


async def test_repeated_key_with_another_body_is_a_conflict(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    await interviews.start(personal, robin, version, "key", **CHOICE)
    other_version = await interviews.system_version(personal, robin, "postgresql")
    changes: list[tuple[str, dict[str, str]]] = [
        (other_version, CHOICE),
        (version, {**CHOICE, "level": "senior"}),
        (version, {**CHOICE, "language": "en"}),
        (version, {**CHOICE, "cv_id": str(uuid4())}),
    ]

    for changed, body in changes:
        refused = await interviews.start(personal, robin, changed, "key", **body)
        assert answer(refused) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert await interviews.counters(personal) == (0, 1)


async def test_key_belongs_to_the_person_and_the_workspace(interviews: Interviews) -> None:
    owner, personal, version = await prepare(interviews, "alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")

    responses = [
        await interviews.start(personal, owner, version, "key", **CHOICE),
        await interviews.start(acme, owner, version, "key", **CHOICE),
        await interviews.start(acme, robin, version, "key", **CHOICE),
    ]

    assert [item.status_code for item in responses] == [201, 201, 201]
    assert len({item.json()["id"] for item in responses}) == 3


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": ""}, {"Idempotency-Key": "k" * 256}])
async def test_key_is_required(interviews: Interviews, headers: dict[str, str]) -> None:
    robin, personal, version = await prepare(interviews)

    response = await robin.request(
        "POST",
        f"/workspaces/{personal}/interview-sessions",
        json={"template_version_id": version, **CHOICE},
        headers=headers,
    )

    assert answer(response) == (422, "VALIDATION_ERROR")


async def test_second_active_session_is_refused_with_the_id_of_the_first(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    first = await interviews.started(personal, robin, version, **CHOICE)

    refused = await interviews.start(personal, robin, version, **CHOICE)
    assert answer(refused) == (409, "INTERVIEW_SESSION_ACTIVE")
    assert refused.json()["active_session_id"] == first
    await interviews.report_start(first, datetime.now(UTC))
    assert answer(await interviews.start(personal, robin, version, **CHOICE)) == (409, "INTERVIEW_SESSION_ACTIVE")

    await interviews.report_finish(first, SessionStatus.ABANDONED)
    await interviews.started(personal, robin, version, **CHOICE)


async def test_database_refuses_a_second_active_session(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    await interviews.started(personal, robin, version, **CHOICE)
    columns = "workspace_id, user_id, title, context, request_hash, created_at, start_deadline"
    copy = (
        f"INSERT INTO interview_sessions (id, idempotency_key, status, {columns})"
        f" SELECT CAST(:id AS uuid), CAST(:key AS varchar), CAST(:status AS varchar), {columns}"
        " FROM interview_sessions LIMIT 1"
    )

    for status in ("created", "in_progress"):
        with pytest.raises(IntegrityError, match="uq_interview_sessions_active"):
            await interviews.query(copy, id=uuid4(), key=uuid4().hex, status=status)
    await interviews.query(copy, id=uuid4(), key=uuid4().hex, status="completed")


async def test_token_holds_only_the_session_for_ten_minutes(
    interviews: Interviews, caplog: pytest.LogCaptureFixture
) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)

    with caplog.at_level(logging.DEBUG):
        response = await interviews.token(personal, robin, session_id)

    assert (response.status_code, response.headers["cache-control"]) == (200, "no-store")
    token, expires_at = response.json()["token"], datetime.fromisoformat(response.json()["expires_at"])
    verifier = InterviewSessionTokenVerifier(interviews.settings.jwt.public_key, INTERVIEW_SESSION_AUDIENCE)
    assert str(verifier.verify(token)) == session_id
    assert timedelta(minutes=9) < expires_at - datetime.now(UTC) <= timedelta(minutes=10)
    assert token not in caplog.text
    # It opens nothing else in Core.
    robin.access_token = token
    assert (await robin.request("GET", "/workspaces")).status_code == 401


async def test_only_the_participant_gets_a_token(interviews: Interviews) -> None:
    owner, personal, version = await prepare(interviews, "alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    session_id = await interviews.started(acme, robin, version, **CHOICE)

    for workspace_id, unknown in ((acme, session_id), (personal, session_id), (acme, str(uuid4()))):
        refused = await interviews.token(workspace_id, owner, unknown)
        assert answer(refused) == (404, "INTERVIEW_SESSION_NOT_FOUND")
    assert (await interviews.token(acme, robin, session_id)).status_code == 200


async def test_removed_member_gets_neither_a_token_nor_the_context(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    session_id = await interviews.started(acme, robin, await interviews.own_version(acme, owner))
    assert (await interviews.context(session_id)).status_code == 200

    removed = await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    assert removed.is_success, removed.text

    assert (await interviews.token(acme, robin, session_id)).status_code == 404
    assert answer(await interviews.context(session_id)) == (404, "INTERVIEW_SESSION_NOT_FOUND")


async def test_blocked_person_takes_no_interview(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    await interviews.query("UPDATE users SET is_blocked = true WHERE id = :id", id=robin.user_id)

    assert not (await interviews.token(personal, robin, session_id)).is_success
    assert (await interviews.context(session_id)).status_code == 404


async def test_closed_organization_ends_the_access(interviews: Interviews) -> None:
    owner, _, version = await prepare(interviews, "alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    session_id = await interviews.started(acme, owner, version, **CHOICE)

    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204

    assert (await interviews.token(acme, owner, session_id)).status_code == 404
    assert (await interviews.context(session_id)).status_code == 404


async def test_context_is_only_for_the_other_services(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)

    for token in (None, "", "wrong", robin.access_token):
        assert (await interviews.context(session_id, token)).status_code == 401
    assert (await interviews.context(session_id, TOKEN)).status_code == 200
    assert (await interviews.context(str(uuid4()))).status_code == 404


async def test_finished_session_gives_no_token_but_keeps_its_context(interviews: Interviews) -> None:
    """A person who lost the connection at the end must still see the last message."""
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    await interviews.report_start(session_id, datetime.now(UTC))
    await interviews.report_finish(session_id, SessionStatus.COMPLETED)

    refused = await interviews.token(personal, robin, session_id)
    assert answer(refused) == (409, "INTERVIEW_SESSION_FINISHED")
    assert (await interviews.context(session_id)).status_code == 200


async def test_overdue_session_expires_and_returns_its_interview_once(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    created_at = datetime.now(UTC)

    interviews.now = created_at + timedelta(minutes=34)
    assert await interviews.expire() == 0
    assert await interviews.counters(personal) == (0, 1)
    interviews.now = created_at + LATE
    assert await interviews.expire() == 1
    assert await interviews.expire() == 0

    assert await interviews.status(session_id) == "expired"
    assert await interviews.counters(personal) == (0, 0)
    assert answer(await interviews.token(personal, robin, session_id)) == (409, "INTERVIEW_SESSION_EXPIRED")
    assert answer(await interviews.context(session_id)) == (409, "INTERVIEW_SESSION_EXPIRED")
    await interviews.started(personal, robin, version, **CHOICE)


async def test_started_session_does_not_expire(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    await interviews.report_start(session_id, datetime.now(UTC))

    interviews.now += timedelta(days=2)
    assert await interviews.expire() == 0

    assert await interviews.status(session_id) == "in_progress"
    assert await interviews.counters(personal) == (1, 0)


async def test_session_without_a_reservation_does_not_stop_the_task(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    boris, of_boris, _ = await prepare(interviews, "boris")
    broken = await interviews.started(personal, robin, version, **CHOICE)
    healthy = await interviews.started(of_boris, boris, version, **CHOICE)
    await interviews.query("DELETE FROM usage_reservations WHERE operation_id = :id", id=UUID(broken))

    interviews.now = datetime.now(UTC) + LATE
    assert await interviews.expire() == 2

    assert {await interviews.status(broken), await interviews.status(healthy)} == {"expired"}
    assert await interviews.counters(of_boris) == (0, 0)


async def test_start_in_time_that_is_reported_late_is_charged_once(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    started_at = datetime.now(UTC) + timedelta(minutes=29)
    interviews.now = datetime.now(UTC) + LATE
    assert await interviews.expire() == 1

    await interviews.report_start(session_id, started_at)
    await interviews.report_start(session_id, started_at)

    assert await interviews.status(session_id) == "in_progress"
    assert await interviews.counters(personal) == (1, 0)
    assert (await interviews.context(session_id)).status_code == 200


async def test_late_start_next_to_a_new_session_keeps_one_active(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    old = await interviews.started(personal, robin, version, **CHOICE)
    started_at = datetime.now(UTC)
    interviews.now = started_at + LATE
    assert await interviews.expire() == 1
    new = await interviews.started(personal, robin, version, **CHOICE)

    await interviews.report_start(old, started_at)

    assert (await interviews.status(old), await interviews.status(new)) == ("expired", "created")
    assert await interviews.counters(personal) == (1, 1)
    assert (await interviews.context(old)).status_code == 200


async def test_deleted_account_leaves_no_trace_in_the_sessions(interviews: Interviews) -> None:
    owner, _, version = await prepare(interviews, "alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    await interviews.accept(robin)
    personal = await interviews.personal(robin)
    await interviews.started(personal, robin, version, cv_id=await interviews.add_cv(personal, robin), **CHOICE)
    shared = await interviews.started(acme, robin, version, cv_id=await interviews.add_cv(acme, robin), **CHOICE)

    deleted = await robin.request("DELETE", "/user/me/")
    assert deleted.status_code == 204, deleted.text

    # The personal workspace took its session with it, and the organization keeps only the fact.
    rows = await interviews.query("SELECT id, user_id, context, status FROM interview_sessions")
    assert [tuple(row) for row in rows] == [(UUID(shared), None, None, "created")]
    assert (await interviews.context(shared)).status_code == 404
    interviews.now = datetime.now(UTC) + LATE
    assert await interviews.expire() == 1
    assert await interviews.counters(acme) == (0, 0)


async def test_deleted_workspace_takes_its_templates_and_sessions(interviews: Interviews) -> None:
    """The session refers to a version of the same workspace, and alone that reference refuses a deletion."""
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    version = await interviews.own_version(acme, owner)
    await interviews.started(acme, owner, version)

    with pytest.raises(IntegrityError, match="interview_sessions"):
        await interviews.query("DELETE FROM training_template_versions WHERE id = :id", id=UUID(version))
    await interviews.query("DELETE FROM workspaces WHERE id = :id", id=UUID(acme))

    [row] = await interviews.query(
        "SELECT (SELECT count(*) FROM interview_sessions) AS sessions,"
        " (SELECT count(*) FROM training_templates WHERE workspace_id IS NOT NULL) AS templates"
    )
    assert tuple(row) == (0, 0)
