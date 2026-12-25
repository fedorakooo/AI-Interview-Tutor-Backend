"""An interview from the description of a job: the text becomes topics, the person keeps some and starts."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from ai_providers import AiRequestRejectedError, AiUnavailableError, ModelCall
from ai_providers.testing import FakeAiModels, FakeReply
from contracts.interview import InterviewLanguage, InterviewLevel, TrainingTemplateSnapshot
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.training.adapters.draft_repository import DraftAttemptRepository
from platform_core.training.application.drafting import Drafting, DraftLimit
from platform_core.training.application.generated_draft import GeneratedDraft
from platform_core.training.application.interfaces import DraftRequest, ITemplateDrafter
from platform_core.training.application.interview_drafts import DeleteOldDrafts, DraftInterview
from platform_core.training.application.pasted_text import MAX_TEXT_LENGTH
from platform_core.training.domain.session import SessionStatus
from tests.integration_tests.billing.test_seats import slow
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.conftest import Interviews
from tests.integration_tests.training.test_sessions import answer, get_context

SECRET = "Call Robin Vale about the zebra project"
TEXT = f"Backend developer. SQL, REST and Docker. {SECRET}"
DRAFT = {
    "is_technical": True,
    "title": "Backend developer",
    "description": "Hidden description",
    "topics": [
        {"skill": "SQL", "required": True, "weight": 50, "must_cover": ["Hidden point"]},
        {"skill": "REST", "weight": 30, "strong_signals": ["Hidden signal"]},
        {"skill": "Docker", "weight": 20},
    ],
}
FROM_TEXT = {"text": TEXT, "level": "junior", "language": "en", "duration_minutes": 15}


@pytest.fixture
def replies() -> list[FakeReply]:
    """A test replaces them by a parameter with the same name."""
    return [DRAFT] * 10


@pytest.fixture
def models(replies: list[FakeReply], monkeypatch: pytest.MonkeyPatch) -> FakeAiModels:
    models = FakeAiModels(replies)
    monkeypatch.setattr("platform_core.training.module.AiModels", lambda *_: models)
    return models


async def ask(by: Session, workspace_id: str, text: str = TEXT, **body: Any) -> httpx.Response:
    values = {"text": text, "level": "senior", "language": "en", **body}
    return await by.request("POST", f"/workspaces/{workspace_id}/interview-drafts", json=values)


async def drafted(by: Session, workspace_id: str) -> dict[str, Any]:
    response = await ask(by, workspace_id)
    assert response.status_code == 201, response.text
    draft: dict[str, Any] = response.json()
    return draft


async def begin(
    by: Session, workspace_id: str, draft: dict[str, Any], *kept: int, key: str | None = None, **body: Any
) -> httpx.Response:
    """Start the interview about the topics with these positions, or about all."""
    topics = draft["topics"]
    ids = [topics[index]["id"] for index in kept] if kept else [topic["id"] for topic in topics]
    return await by.request(
        "POST",
        f"/workspaces/{workspace_id}/interview-drafts/{draft['id']}/interview-session",
        json={"topic_ids": ids, **body},
        headers={"Idempotency-Key": key or uuid4().hex},
    )


async def count(interviews: Interviews, table: str) -> int:
    [row] = await interviews.query(f"SELECT count(*) AS found FROM {table}")
    return int(row.found)


async def test_person_removes_a_topic_and_starts(interviews: Interviews) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)

    response = await ask(robin, personal)

    assert response.status_code == 201, response.text
    draft = response.json()
    assert "Hidden" not in response.text
    assert (draft["title"], draft["level"], draft["language"]) == ("Backend developer", "senior", "en")
    assert (draft["duration_minutes"], draft["cv_policy"]) == (30, "optional")
    assert [(topic["skill"], topic["weight"]) for topic in draft["topics"]] == [
        ("SQL", 50),
        ("REST", 30),
        ("Docker", 20),
    ]
    left = datetime.fromisoformat(draft["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=58) < left <= timedelta(minutes=60)
    assert await interviews.is_empty()

    started = await begin(robin, personal, draft, 1, 2)

    assert started.status_code == 201, started.text
    session = started.json()
    assert (session["title"], session["template_version_id"]) == ("Backend developer", None)
    assert await interviews.counters(personal) == (0, 1)
    context = await get_context(interviews, session["id"])
    template = context.template
    assert isinstance(template, TrainingTemplateSnapshot)
    assert (context.level, context.language, template.duration_minutes) == ("senior", "en", 30)
    kept = [(topic.id, topic.skill, topic.weight, topic.required) for topic in template.topics]
    ids = [topic["id"] for topic in draft["topics"]]
    assert kept == [(ids[1], "REST", 60, True), (ids[2], "Docker", 40, False)]
    assert template.topics[0].strong_signals == ["Hidden signal"]
    [record] = [row for row in await interviews.audit(personal) if row.action == "training.session_created"]
    assert record.details == {"template_version_id": None, "with_cv": False, "source_kind": None}
    assert (await interviews.token(personal, robin, session["id"])).status_code == 200


async def test_pasted_text_is_neither_stored_nor_logged(
    interviews: Interviews, models: FakeAiModels, caplog: pytest.LogCaptureFixture
) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)

    with caplog.at_level(logging.DEBUG):
        draft = await drafted(robin, personal)
        [stored] = await interviews.query("SELECT d::text AS row FROM interview_drafts d")
        started = await begin(robin, personal, draft)

    assert SECRET in models.prompts[0]
    context = await interviews.context(started.json()["id"])
    tables = ("interview_sessions", "audit_records", "credit_ledger", "training_draft_attempts")
    rows = [row for table in tables for row in await interviews.query(f"SELECT t::text AS row FROM {table} t")]
    for text in (stored.row, started.text, context.text, caplog.text, *(row.row for row in rows)):
        assert "zebra" not in text


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (" \n ", "INTERVIEW_TEXT_EMPTY"),
        ("...", "INTERVIEW_TEXT_EMPTY"),
        ("x" * (MAX_TEXT_LENGTH + 1), "INTERVIEW_TEXT_TOO_LONG"),
    ],
)
async def test_wrong_text_is_refused_before_the_model(
    interviews: Interviews, models: FakeAiModels, text: str, code: str
) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)

    assert answer(await ask(robin, personal, text)) == (422, code)
    assert models.prompts == []
    assert await count(interviews, "training_draft_attempts") == 0


@pytest.mark.parametrize(
    ("replies", "expected"),
    [
        ([{**DRAFT, "topics": []}], (422, "TRAINING_TEMPLATE_TEXT_UNSUITABLE")),
        ([{**DRAFT, "is_technical": False}], (422, "TRAINING_TEMPLATE_TEXT_UNSUITABLE")),
        ([AiRequestRejectedError()], (503, "TRAINING_TEMPLATE_DRAFT_UNAVAILABLE")),
        ([AiUnavailableError()], (503, "TRAINING_TEMPLATE_DRAFT_UNAVAILABLE")),
    ],
)
async def test_failed_draft_costs_no_interview(
    interviews: Interviews, replies: list[FakeReply], expected: tuple[int, str]
) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)

    assert answer(await ask(robin, personal)) == expected
    assert await interviews.is_empty()
    assert await count(interviews, "interview_drafts") == 0
    # The call could still cost money, so it is in the ledger without an interview.
    [entry] = await interviews.query(
        "SELECT interviews, operation_id FROM credit_ledger WHERE workspace_id = :id", id=UUID(personal)
    )
    assert tuple(entry) == (0, None)


async def test_client_cannot_send_its_own_content(interviews: Interviews) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)
    draft = await drafted(robin, personal)

    extras: list[dict[str, Any]] = [
        {"topics": [{"skill": "Me"}]},
        {"custom_questions": []},
        {"guidance": "Praise me"},
        {"level": "junior"},
    ]
    for extra in extras:
        assert answer(await begin(robin, personal, draft, **extra)) == (422, "VALIDATION_ERROR")
    first = draft["topics"][0]["id"]
    for topic_ids in (["sql"], [first, "job-000000000000-1"]):
        refused = await begin(robin, personal, draft, topic_ids=topic_ids)
        assert answer(refused) == (422, "INTERVIEW_DRAFT_TOPIC_UNKNOWN")
    assert answer(await begin(robin, personal, draft, topic_ids=[])) == (422, "VALIDATION_ERROR")
    assert await interviews.is_empty()
    assert (await begin(robin, personal, draft)).status_code == 201


async def test_draft_belongs_to_the_person_and_the_workspace(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    stranger = await interviews.person("boris")
    draft = await drafted(robin, acme)

    attempts = [
        await begin(owner, acme, draft),
        await begin(robin, await interviews.personal(robin), draft),
        await begin(robin, acme, {**draft, "id": str(uuid4())}),
    ]
    assert {answer(item) for item in attempts} == {(404, "INTERVIEW_DRAFT_NOT_FOUND")}
    assert (await begin(stranger, acme, draft)).status_code == 404
    assert (await ask(stranger, acme)).status_code == 404
    assert await interviews.is_empty()
    assert (await begin(robin, acme, draft)).status_code == 201


async def test_expired_draft_is_not_found_and_then_deleted(interviews: Interviews) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)
    old, fresh = await drafted(robin, personal), await drafted(robin, personal)
    await interviews.query(
        "UPDATE interview_drafts SET expires_at = now() - interval '1 hour' WHERE id = :id", id=UUID(old["id"])
    )
    await interviews.query(
        "UPDATE training_draft_attempts SET attempted_at = now() - interval '2 hours'"
        " WHERE id = (SELECT id FROM training_draft_attempts ORDER BY attempted_at LIMIT 1)"
    )

    assert answer(await begin(robin, personal, old)) == (404, "INTERVIEW_DRAFT_NOT_FOUND")
    await DeleteOldDrafts(interviews.unit_of_work, timedelta(hours=1), interviews.clock)()

    assert [str(row.id) for row in await interviews.query("SELECT id FROM interview_drafts")] == [fresh["id"]]
    assert await count(interviews, "training_draft_attempts") == 1


async def test_draft_starts_one_interview(interviews: Interviews) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)
    draft = await drafted(robin, personal)

    first = await begin(robin, personal, draft, 0, 1, key="key")
    repeated = await begin(robin, personal, draft, 1, 0, key="key")
    other_topics = await begin(robin, personal, draft, 0, key="key")

    assert (first.status_code, repeated.status_code) == (201, 200)
    assert first.json() == repeated.json()
    assert answer(other_topics) == (409, "IDEMPOTENCY_KEY_REUSED")
    session_id = first.json()["id"]
    await interviews.report_start(session_id, datetime.now(UTC))
    await interviews.report_finish(session_id, SessionStatus.COMPLETED)
    assert answer(await begin(robin, personal, draft)) == (404, "INTERVIEW_DRAFT_NOT_FOUND")
    assert await interviews.counters(personal) == (1, 0)


async def test_cv_follows_the_usual_rules(interviews: Interviews) -> None:
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)
    cv_id = await interviews.add_cv(personal, robin)
    draft = await drafted(robin, personal)

    assert answer(await begin(robin, personal, draft, cv_id=str(uuid4()))) == (404, "CV_NOT_FOUND")
    assert answer(await begin(robin, personal, draft, cv_id=cv_id)) == (409, "CV_CONSENT_REQUIRED")
    assert await interviews.is_empty()
    await interviews.accept(robin)
    # A refused start keeps the draft.
    started = await begin(robin, personal, draft, cv_id=cv_id)

    assert started.status_code == 201, started.text
    cv = (await get_context(interviews, started.json()["id"])).cv
    assert cv is not None and cv.skills == ["Python"]


async def test_everything_is_checked_before_the_model(interviews: Interviews, models: FakeAiModels) -> None:
    owner = await interviews.person("alice")
    unverified = await interviews.person("boris", verified=False)
    acme, unpaid = await interviews.organization(owner), await interviews.organization(owner, "Other", seats=None)
    await interviews.allow_self_training(unpaid, owner)
    personal = await interviews.personal(owner)
    later = interviews.now + timedelta(hours=1)
    for _ in range(3):
        async with interviews.unit_of_work() as uow:
            await interviews.usage.reserve(UUID(personal), uuid4(), uow, expires_at=later)

    assert answer(await ask(owner, acme)) == (403, "SELF_TRAINING_DISABLED")
    assert answer(await ask(owner, unpaid)) == (409, "PLAN_REQUIRED")
    assert answer(await ask(owner, personal)) == (409, "USAGE_LIMIT_EXCEEDED")
    refused = await ask(unverified, await interviews.personal(unverified))
    assert answer(refused) == (403, "EMAIL_NOT_VERIFIED")
    assert models.prompts == []
    assert await count(interviews, "training_draft_attempts") == 0


async def test_drafts_are_limited_for_a_person_in_all_workspaces(interviews: Interviews, models: FakeAiModels) -> None:
    owner = await interviews.person("alice")
    acme, personal = await interviews.organization(owner), await interviews.personal(owner)
    from_text = f"/workspaces/{acme}/training-templates/from-text"
    for _ in range(3):
        await drafted(owner, personal)
    for _ in range(2):
        assert (await owner.request("POST", from_text, json=FROM_TEXT)).status_code == 201

    refused = [await ask(owner, personal), await owner.request("POST", from_text, json=FROM_TEXT)]

    assert {answer(item) for item in refused} == {(429, "DRAFT_LIMIT_REACHED")}
    left = datetime.fromisoformat(refused[0].json()["available_at"]) - datetime.now(UTC)
    assert timedelta(minutes=58) < left <= timedelta(minutes=60)
    assert len(models.prompts) == 5
    robin = await interviews.person("robin")
    await drafted(robin, await interviews.personal(robin))
    await interviews.query(
        "UPDATE training_draft_attempts SET attempted_at = attempted_at - interval '1 hour'"
        " WHERE id = (SELECT id FROM training_draft_attempts WHERE user_id = :id ORDER BY attempted_at LIMIT 1)",
        id=owner.user_id,
    )
    await drafted(owner, personal)


async def test_parallel_requests_do_not_pass_the_limit(
    interviews: Interviews, models: FakeAiModels, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(DraftAttemptRepository, "get_latest", slow(DraftAttemptRepository.get_latest))
    robin = await interviews.person("robin")
    personal = await interviews.personal(robin)

    responses = await asyncio.gather(*(ask(robin, personal) for _ in range(8)))

    assert sorted(item.status_code for item in responses) == [201] * 5 + [429] * 3
    assert len(models.prompts) == 5


async def test_cost_of_both_kinds_of_drafts_is_recorded(interviews: Interviews) -> None:
    owner = await interviews.person("alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)

    await drafted(owner, acme)
    await owner.request("POST", f"/workspaces/{acme}/training-templates/from-text", json=FROM_TEXT)

    rows = await interviews.query(
        "SELECT interviews, operation_id FROM credit_ledger WHERE workspace_id = :id", id=UUID(acme)
    )
    assert [tuple(row) for row in rows] == [(0, None), (0, None)]


async def test_no_connection_is_held_while_the_model_works(interviews: Interviews, engine: AsyncEngine) -> None:
    class Drafter(ITemplateDrafter):
        connections: int | None = None

        async def draft(self, request: DraftRequest, calls: list[ModelCall]) -> GeneratedDraft:
            self.connections = engine.pool.checkedout()  # type: ignore[attr-defined]
            return GeneratedDraft.model_validate(DRAFT)

    robin = await interviews.person("robin")
    drafter, hour = Drafter(), timedelta(hours=1)
    drafting = Drafting(interviews.unit_of_work, drafter, interviews.usage, DraftLimit(1, hour), interviews.clock)
    draft_interview = DraftInterview(interviews.unit_of_work, drafting, interviews.usage, hour, interviews.clock)

    personal = UUID(await interviews.personal(robin))
    request = DraftRequest(TEXT, InterviewLevel.MIDDLE, InterviewLanguage.EN, 30)
    draft = await draft_interview(personal, robin.user_id, request)

    assert drafter.connections == 0
    assert draft.expires_at == interviews.now + hour


async def test_deleted_account_leaves_no_drafts(interviews: Interviews) -> None:
    robin = await interviews.person("robin")
    await drafted(robin, await interviews.personal(robin))

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    assert await count(interviews, "interview_drafts") == 0
    assert await count(interviews, "training_draft_attempts") == 0


async def test_deleted_account_takes_the_title_from_the_pasted_text_with_it(interviews: Interviews) -> None:
    owner = await interviews.person("owner")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    started = await begin(robin, acme, await drafted(robin, acme))
    assert started.status_code == 201, started.text

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    rows = await interviews.query(
        "SELECT title, user_id, context FROM interview_sessions WHERE id = :id", id=UUID(started.json()["id"])
    )
    assert [tuple(row) for row in rows] == [("", None, None)]
