import asyncio
import json
import logging
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from platform_core.assessment.application.texts import RESULT_LIFETIME
from tests.integration_tests.assessment.conftest import (
    ADEQUATE,
    STRONG,
    WEAK,
    Reports,
    abandoned,
    completed,
    failed_texts,
    ids,
)
from tests.integration_tests.assessment.test_history import body
from tests.integration_tests.training.conftest import TOKEN

PREFERENCES = "/user/me/notification-preferences"
REQUIRED = ("data_structures", "functions_objects", "errors_resources")


async def test_ended_interview_gets_scores_before_any_text(reports: Reports) -> None:
    robin = await reports.person("robin")

    session_id = await reports.report(robin)

    assessment = await reports.assessment(session_id)
    assert (assessment.status, assessment.overall_score, assessment.is_partial) == ("generating", 100, False)
    assert (assessment.algorithm_version, assessment.template_version) == ("scoring-2", 1)
    assert assessment.user_id == robin.user_id
    assert await reports.verdicts(session_id) == {"strong": 5}
    # The worker gets only an id. Runtime sees the token of the service.
    [task] = await reports.tasks()
    assert task.body == {"assessment_id": str(assessment.id)}
    [request] = reports.runtime.requests
    assert request.url.path == f"/api/internal/session-results/{session_id}"
    assert await reports.report_emails() == []


async def test_repeated_and_mixed_messages_create_one_report(reports: Reports) -> None:
    session_id = await reports.interview(await reports.person("robin"))
    await reports.conduct(session_id)
    for order in permutations([completed(session_id), completed(session_id), abandoned(session_id)]):
        await reports.deliver(*order)
        await reports.collect()

    assert not await reports.collect()
    await reports.assessment(session_id)
    assert len(await reports.tasks()) == 1
    assert len(reports.runtime.requests) == 1


async def test_parallel_instances_ask_runtime_once_and_store_one_report(reports: Reports) -> None:
    session_id = await reports.interview(await reports.person("robin"))
    await reports.conduct(session_id)
    await asyncio.gather(*(reports.deliver(completed(session_id)) for _ in range(3)))

    done = await asyncio.gather(*(reports.collect() for _ in range(4)))

    assert sum(done) == 1
    assert await reports.verdicts(session_id) == {"strong": 5}
    assert len(await reports.tasks()) == 1


async def test_late_answer_of_a_slow_request_changes_nothing(reports: Reports) -> None:
    """The first request takes longer than the pause before the next one, which another instance makes."""
    session_id = await reports.interview(await reports.person("robin"))
    await reports.conduct(session_id)
    await reports.deliver(completed(session_id))

    async def let_another_instance_finish() -> None:
        reports.runtime.on_request = None
        reports.wait(minutes=10)
        assert await reports.collect()

    reports.runtime.on_request = let_another_instance_finish
    assert await reports.collect()

    assert await reports.verdicts(session_id) == {"strong": 5}
    assert len(await reports.tasks()) == 1


async def test_no_transaction_is_open_during_the_request_to_runtime(reports: Reports) -> None:
    session_id = await reports.interview(await reports.person("robin"))
    await reports.conduct(session_id)
    await reports.deliver(completed(session_id))
    waiting = []

    async def look_at_the_database() -> None:
        await reports.query("SELECT id FROM assessments FOR UPDATE NOWAIT")
        waiting.extend(
            await reports.query(
                "SELECT pid FROM pg_stat_activity"
                " WHERE datname = current_database() AND state = 'idle in transaction' AND pid <> pg_backend_pid()"
            )
        )

    reports.runtime.on_request = look_at_the_database
    assert await reports.collect()

    assert waiting == []
    assert (await reports.assessment(session_id)).status == "generating"


@pytest.mark.parametrize("problem", [{"is_down": True}, {"status": 500}, {"status": 401}, {"status": 409}])
async def test_report_is_created_after_runtime_comes_back(
    reports: Reports, problem: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    session_id = await reports.interview(await reports.person("robin"))
    await reports.conduct(session_id)
    await reports.deliver(completed(session_id))
    for name, value in problem.items():
        setattr(reports.runtime, name, value)

    with caplog.at_level(logging.WARNING):
        # Runtime is down for hours. The pauses become longer, but never longer than 5 minutes.
        for _ in range(30):
            assert await reports.collect()
            assert not await reports.collect()
            reports.wait(minutes=5)
    assert (await reports.assessment(session_id)).status == "collecting"
    assert session_id in caplog.text and TOKEN not in caplog.text

    reports.runtime.is_down, reports.runtime.status = False, None
    assert await reports.collect()
    assert (await reports.assessment(session_id)).status == "generating"


async def test_session_that_runtime_does_not_know_is_given_up(reports: Reports) -> None:
    session_id = await reports.interview(await reports.person("robin"))
    await reports.deliver(completed(session_id))

    while await reports.collect():
        reports.wait(minutes=5)

    assessment = await reports.assessment(session_id)
    assert (assessment.status, assessment.failure_code) == ("failed", "SESSION_RESULT_NOT_FOUND")
    assert len(reports.runtime.requests) == 10
    assert await reports.report_emails() == []


async def test_messages_about_unknown_sessions_are_ignored(reports: Reports) -> None:
    await reports.deliver(completed(str(uuid4())), abandoned(str(uuid4())), failed_texts(uuid4()))

    assert await reports.query("SELECT id FROM assessments") == []


async def test_interview_without_an_assessed_answer_has_no_report(reports: Reports) -> None:
    for name, event in (("robin", abandoned), ("boris", completed)):
        session_id = await reports.interview(await reports.person(name))
        await reports.conduct(session_id, {})
        await reports.deliver(event(session_id))
        assert await reports.collect()

        assessment = await reports.assessment(session_id)
        assert (assessment.status, assessment.overall_score) == ("not_assessed", None)
        assert await reports.verdicts(session_id) == {}
    assert await reports.tasks() == []
    assert await reports.report_emails() == []


async def test_completeness_depends_on_the_required_topics_and_not_on_the_ending(reports: Reports) -> None:
    cases = [
        ("alice", abandoned, dict.fromkeys(REQUIRED, STRONG), 100, False),
        ("boris", completed, dict.fromkeys(REQUIRED, STRONG), 100, False),
        ("clara", abandoned, {REQUIRED[0]: STRONG}, None, True),
        ("denis", completed, {REQUIRED[0]: STRONG}, None, True),
    ]
    for name, event, levels, score, is_partial in cases:
        session_id = await reports.interview(await reports.person(name))
        await reports.conduct(session_id, levels)
        await reports.deliver(event(session_id))
        assert await reports.collect()

        assessment = await reports.assessment(session_id)
        assert (assessment.status, assessment.overall_score, assessment.is_partial) == ("generating", score, is_partial)
        assert await reports.verdicts(session_id) == {"strong": len(levels), "not_assessed": 5 - len(levels)}


async def test_hint_is_marked_and_does_not_change_the_score(reports: Reports) -> None:
    scores = []
    for name, assisted in (("robin", False), ("boris", True)):
        session_id = await reports.report(await reports.person(name), levels=ADEQUATE, assisted=assisted)
        scores.append((await reports.assessment(session_id)).overall_score)
        marks = {
            item["is_assisted"] for topic in (await reports.details(session_id)).topics for item in topic["evidence"]
        }
        assert marks == {assisted}

    assert scores == [50, 50]


async def test_wrong_quote_never_reaches_a_report(reports: Reports, caplog: pytest.LogCaptureFixture) -> None:
    session_id = await reports.interview(await reports.person("robin"))
    await reports.conduct(session_id)
    result = reports.runtime.results[session_id]
    first = result.evidence[0]
    quote = first.quotes[0].model_copy(update={"text": first.quotes[0].text.upper()})
    forged = first.model_copy(update={"quotes": [quote]})
    reports.runtime.results[session_id] = result.model_copy(update={"evidence": [forged, *result.evidence[1:]]})
    await reports.deliver(completed(session_id))

    assert await reports.collect()

    assessment = await reports.assessment(session_id)
    assert (assessment.status, assessment.failure_code) == ("failed", "INCONSISTENT_RESULT")
    assert await reports.query("SELECT * FROM assessment_details") == []
    assert "private answer" not in caplog.text.lower()


async def test_worker_reads_quotes_without_the_transcript(reports: Reports) -> None:
    session_id = await reports.report(await reports.person("robin"), levels={REQUIRED[0]: WEAK}, answers=1)
    assessment = await reports.assessment(session_id)

    response = await reports.texts_input(assessment.id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["language"], body["session_id"]) == ("ru", session_id)
    [topic] = body["topics"]
    assert topic["topic_id"] == REQUIRED[0]
    assert topic["evidence"][0]["quotes"] == [f"Private answer 0 about {REQUIRED[0]}"]
    assert "said in full" not in response.text and "Question about" not in response.text
    for token in (None, "", "wrong"):
        assert (await reports.texts_input(assessment.id, token)).status_code == 401
    assert (await reports.texts_input(uuid4())).status_code == 404


async def test_skipped_answer_is_not_quoted(reports: Reports) -> None:
    session_id = await reports.report(await reports.person("robin"), levels=WEAK, skipped=True)

    response = await reports.texts_input((await reports.assessment(session_id)).id)

    evidence = [item for topic in response.json()["topics"] for item in topic["evidence"]]
    assert {(item["is_skipped"], len(item["quotes"])) for item in evidence} == {(True, 0)}
    assert "Не знаю" not in json.dumps((await reports.details(session_id)).topics, ensure_ascii=False)


async def test_texts_make_the_report_ready_and_send_one_email_without_scores(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.report(robin)
    event = await reports.texts(session_id)

    await reports.deliver(event)

    assessment, details = await reports.assessment(session_id), await reports.details(session_id)
    assert (assessment.status, assessment.overall_score) == ("ready", 100)
    assert (details.summary, details.prompt_version, details.model) == (
        "A clear summary.",
        "report-texts-1",
        "openai:test",
    )
    assert {item["explanation"] for item in details.topics} == {"A clear explanation."}
    await reports.deliver(event, failed_texts(assessment.id), completed(session_id))
    assert (await reports.assessment(session_id)).status == "ready"
    assert (await reports.texts_input(assessment.id)).status_code == 404
    [email] = await reports.report_emails()
    assert (email["to"], email["category"]) == ("robin@example.com", "notification")
    query = f"workspace_id={assessment.workspace_id}&session_id={session_id}"
    assert email["params"] == {"link": f"{reports.settings.frontend.interview_report_url}?{query}"}


async def test_failed_worker_leaves_the_scores_and_the_evidence(reports: Reports) -> None:
    session_id = await reports.report(await reports.person("robin"))
    assessment = await reports.assessment(session_id)

    await reports.deliver(failed_texts(assessment.id), failed_texts(assessment.id))

    stored = await reports.assessment(session_id)
    assert (stored.status, stored.overall_score) == ("ready_without_narrative", 100)
    details = await reports.details(session_id)
    assert details.summary.startswith("Что получилось хорошо: ") and details.model is None
    assert all(topic["evidence"] and topic["explanation"] is None for topic in details.topics)
    assert len(await reports.report_emails()) == 1

    # The worker has written the texts after all.
    await reports.deliver(await reports.texts(session_id))
    assert (await reports.assessment(session_id)).status == "ready"
    assert len(await reports.report_emails()) == 1
    # Other modules hear about the report once too.
    events = await reports.query("SELECT body FROM outbox_messages WHERE routing_key = 'interview_report.ready'")
    assert [row.body["payload"] for row in events] == [{"assessment_id": str(assessment.id), "session_id": session_id}]


async def test_person_reads_the_scores_while_the_worker_is_silent_and_after_it_failed(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    session_id = await reports.report(robin, levels=dict.fromkeys(REQUIRED, ADEQUATE))
    seen = [await body(personal, robin, session_id, "/report")]

    # The worker does not answer the first task and the repeated one.
    for _ in range(2):
        reports.wait(minutes=15)
        assert await reports.finish_overdue()
        seen.append(await body(personal, robin, session_id, "/report"))
    boris = await reports.person("boris")
    refused = await reports.report(boris, levels=dict.fromkeys(REQUIRED, ADEQUATE))
    await reports.deliver(failed_texts((await reports.assessment(refused)).id))
    seen.append(await body(await reports.personal(boris), boris, refused, "/report"))

    expected = ["generating", "generating", "ready_without_narrative", "ready_without_narrative"]
    assert [report["status"] for report in seen] == expected
    for report in seen:
        assert (report["overall_score"], report["is_partial"]) == (50, False)
        verdicts = {topic["topic_id"]: topic["verdict"] for topic in report["topics"]}
        assert {topic_id for topic_id, verdict in verdicts.items() if verdict == "adequate"} == set(REQUIRED)
        assert set(verdicts.values()) == {"adequate", "not_assessed"} and len(verdicts) == 5
        assert report["summary"].startswith("Что получилось хорошо: ")
        assert all(topic["explanation"] is None for topic in report["topics"])
        assert all(topic["answers"] for topic in report["topics"] if topic["verdict"] == "adequate")


async def test_silent_worker_gets_the_task_once_more_and_then_the_report_is_finished(reports: Reports) -> None:
    session_id = await reports.report(await reports.person("robin"))
    assert not await reports.finish_overdue()

    reports.wait(minutes=15)
    assert await reports.finish_overdue()
    assert not await reports.finish_overdue()
    assert (await reports.assessment(session_id)).status == "generating"
    tasks = await reports.tasks()
    assert len(set(ids(tasks))) == 2 and tasks[0].body == tasks[1].body

    reports.wait(minutes=15)
    assert await reports.finish_overdue()
    assert (await reports.assessment(session_id)).status == "ready_without_narrative"
    assert len(await reports.tasks()) == 2
    assert len(await reports.report_emails()) == 1


@pytest.mark.parametrize(
    "summary",
    [
        'You said "I have never used any list" to us.',
        "This answer is a red flag.",
    ],
)
async def test_unsafe_texts_are_not_shown_and_the_score_stays(reports: Reports, summary: str) -> None:
    robin = await reports.person("robin")
    session_id = await reports.report(robin)

    await reports.deliver(await reports.texts(session_id, summary))

    assessment = await reports.assessment(session_id)
    assert (assessment.status, assessment.overall_score) == ("ready_without_narrative", 100)
    details = await reports.details(session_id)
    assert details.summary != summary and details.model is None
    report = await body(await reports.personal(robin), robin, session_id, "/report")
    assert (report["status"], report["overall_score"]) == ("ready_without_narrative", 100)
    assert summary not in json.dumps(report, ensure_ascii=False)
    assert len(await reports.report_emails()) == 1


async def test_text_with_a_link_costs_only_itself(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.report(robin)

    await reports.deliver(await reports.texts(session_id, "Read https://foreign.test/lists before the next interview."))

    report = await body(await reports.personal(robin), robin, session_id, "/report")
    assert (report["status"], report["overall_score"]) == ("ready", 100)
    assert "foreign.test" not in json.dumps(report)
    assert report["summary"] and any(topic["explanation"] for topic in report["topics"])


async def test_package_links_are_removed_but_technical_identifiers_survive(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.report(robin)
    result = await reports.texts(session_id, "Start at go.dev/tour/.")
    texts = result.payload.texts
    explanation = "You explained std::io and src/main.rs clearly."
    topics = [
        topic.model_copy(update={"explanation": explanation, "improvement": "See docs.rs/tokio."})
        for topic in texts.topics
    ]
    payload = result.payload.model_copy(update={"texts": texts.model_copy(update={"topics": topics})})
    await reports.deliver(result.model_copy(update={"payload": payload}))

    report = await body(await reports.personal(robin), robin, session_id, "/report")
    assert (report["status"], report["overall_score"]) == ("ready", 100)
    assert report["summary"] and "go.dev" not in json.dumps(report)
    assert "docs.rs" not in json.dumps(report)
    assert report["topics"] and all(topic["explanation"] == explanation for topic in report["topics"])
    assert all(topic["improvement"] is None for topic in report["topics"])


async def test_nobody_without_the_right_gets_the_email(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    sessions = {}
    for name in ("silent", "blocked", "unverified", "former"):
        person = await reports.join(acme, owner, name)
        sessions[name] = (person, await reports.report(person, acme))
    await sessions["silent"][0].request("PUT", PREFERENCES, json={"email_interview_complete": False})
    for column, value, name in (("is_blocked", "true", "blocked"), ("is_email_verified", "false", "unverified")):
        person = sessions[name][0]
        await reports.query(f"UPDATE users SET {column} = {value} WHERE id = :id", id=person.user_id)
    await owner.request("DELETE", f"/workspaces/{acme}/members/{sessions['former'][0].user_id}")

    for _, session_id in sessions.values():
        await reports.deliver(await reports.texts(session_id))
        assert (await reports.assessment(session_id)).status == "ready"

    assert await reports.report_emails() == []


async def test_deleted_account_leaves_only_the_scores_to_the_organization(reports: Reports) -> None:
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    robin = await reports.join(acme, owner, "robin")
    ready = await reports.finished_report(robin, acme)
    assert (await reports.complain(acme, robin, ready)).status_code == 200
    await reports.deliver_end(ready)
    generating = await reports.report(robin, acme)
    late_texts = await reports.texts(generating)
    await reports.deliver_end(generating)
    collecting = await reports.interview(robin, acme)
    await reports.conduct(collecting)
    await reports.deliver(completed(collecting))

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    await reports.deliver(late_texts, completed(collecting))
    assert not await reports.collect()
    reports.wait(days=1)
    assert not await reports.finish_overdue()
    rows = [await reports.assessment(item) for item in (ready, generating, collecting)]
    assert [(row.status, row.overall_score, row.user_id) for row in rows] == [
        ("ready", 100, None),
        ("ready_without_narrative", 100, None),
        ("failed", None, None),
    ]
    assert rows[2].failure_code == "ACCOUNT_DELETED"
    assert await reports.query("SELECT assessment_id FROM assessment_details") == []
    assert await reports.query("SELECT id FROM assessment_feedback") == []
    assert await reports.verdicts(ready) == {"strong": 5}


async def test_deleted_personal_account_leaves_nothing(reports: Reports) -> None:
    robin = await reports.person("robin")
    await reports.finished_report(robin)

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    assert await reports.query("SELECT id FROM assessments") == []


async def test_results_with_texts_live_in_no_queue_longer_than_a_week(reports: Reports) -> None:
    [finished, texts] = reports.subscriptions

    assert finished.message_ttl is None
    assert texts.message_ttl == RESULT_LIFETIME
    assert RESULT_LIFETIME.days == 7


async def test_database_keeps_the_rules_of_the_scores(reports: Reports) -> None:
    session_id = await reports.report(await reports.person("robin"))
    for change, constraint in (
        ("overall_score = NULL", "partial"),
        ("is_partial = true", "partial"),
        ("overall_score = 101", "overall_score"),
        ("due_at = NULL", "due_at"),
        ("algorithm_version = NULL", "scored"),
    ):
        with pytest.raises(IntegrityError, match=f"ck_assessments_{constraint}"):
            await reports.query(f"UPDATE assessments SET {change} WHERE session_id = :id", id=UUID(session_id))
