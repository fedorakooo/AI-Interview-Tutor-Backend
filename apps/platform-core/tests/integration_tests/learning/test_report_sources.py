from typing import Any
from uuid import UUID, uuid4

import pytest
from ai_providers import AiUnavailableError

from tests.integration_tests.learning.conftest import (
    CONCURRENCY,
    DATA_STRUCTURES,
    SOURCES,
    Learning,
    choose,
    entry,
    titles,
)
from tests.integration_tests.training.conftest import content

CATALOGUE_URLS = {item.url for item in SOURCES}
PREFERENCES = "/users/me/source-preferences"


async def test_weak_topic_gets_the_sources_of_its_level_and_language(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.python_report(robin, "data_structures")
    # The model has no reply, so the test fails if it is asked.
    await learning.match()

    response = await learning.read(robin, session_id)

    assert response.headers["cache-control"] == "no-store"
    [topic] = response.json()["topics"]
    assert (topic["topic_id"], topic["title"]) == ("data_structures", "Структуры данных и изменяемость")
    assert (topic["is_approximate"], topic["matched_title"]) == (False, None)
    assert set(titles(topic)) == {"lists-article", "lists-book", "lists-docs"}
    assert set(topic["sources"][0]) == {"id", "url", "title", "format", "level", "language"}
    assert await learning.demand() == {}


async def test_only_the_person_sees_the_sources(learning: Learning) -> None:
    robin, boris = await learning.reports.person("robin"), await learning.reports.person("boris")
    session_id = await learning.python_report(robin, "data_structures")
    personal = await learning.reports.personal(robin)

    assert (await learning.read(boris, session_id, personal)).status_code == 404
    assert (await learning.read(boris, session_id)).status_code == 404
    assert (await learning.read(robin, str(uuid4()))).status_code == 404

    owner = await learning.reports.person("alice")
    acme = await learning.reports.organization(owner)
    await learning.reports.enter(acme, owner, robin)
    assert (await learning.read(robin, session_id, acme)).status_code == 404
    assert (await learning.read(owner, session_id, acme)).status_code == 404


async def test_report_without_scores_or_weak_topics_has_no_topics(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.reports.interview(robin)
    assert await learning.topics(robin, session_id) == []

    boris = await learning.reports.person("boris")
    assert await learning.topics(boris, await learning.reports.report(boris)) == []


async def test_close_topic_is_marked(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.backend_report(robin, "reliability")
    [before] = await learning.topics(robin, session_id)
    assert (before["is_approximate"], before["matched_title"], before["sources"]) == (False, None, [])

    await learning.match(choose(CONCURRENCY))

    [topic] = await learning.topics(robin, session_id)
    assert (topic["is_approximate"], topic["matched_title"]) == (True, "Python: Конкурентность и asyncio")
    assert titles(topic) == ["asyncio"]


@pytest.mark.parametrize(
    "reply",
    [
        choose("https://evil.example/book"),
        # A topic that exists, but the model did not get it, because the catalogue has no sources about it.
        choose("python.testing"),
        choose(CONCURRENCY, number=7),
        choose(None),
        {"matches": []},
    ],
)
async def test_wrong_answer_of_the_model_gives_no_links(learning: Learning, reply: dict[str, Any]) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.backend_report(robin, "reliability")

    await learning.match(reply)

    response = await learning.read(robin, session_id)
    [topic] = response.json()["topics"]
    assert (topic["is_approximate"], topic["matched_title"], topic["sources"]) == (False, None, [])
    assert "evil" not in response.text


async def test_every_link_is_from_the_catalogue(learning: Learning) -> None:
    robin, boris = await learning.reports.person("robin"), await learning.reports.person("boris")
    exact, close = await learning.python_report(robin), await learning.backend_report(boris)
    choices = [
        {"topic_number": number, "catalogue_topic_id": topic}
        for number, topic in enumerate([DATA_STRUCTURES, "https://evil.example", CONCURRENCY], start=1)
    ]
    # The first request is about the topics of Python that have no sources in this catalogue.
    await learning.match({"matches": choices}, {"matches": choices})

    found = [*await learning.topics(robin, exact), *await learning.topics(boris, close)]
    urls = {item["url"] for topic in found for item in topic["sources"]}
    assert urls and urls <= CATALOGUE_URLS


async def test_report_opens_while_the_model_is_unavailable(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    personal = await learning.reports.personal(robin)
    session_id = await learning.backend_report(robin, "reliability")
    counters = await learning.reports.counters(personal)

    await learning.match(AiUnavailableError())

    [topic] = await learning.topics(robin, session_id)
    assert (topic["title"], topic["sources"]) == ("Надёжность и интеграции", [])
    report = await robin.request("GET", f"/workspaces/{personal}/interview-sessions/{session_id}/report")
    assert report.status_code == 200, report.text

    learning.reports.wait(minutes=1)
    await learning.match(choose(CONCURRENCY))
    [topic] = await learning.topics(robin, session_id)
    assert titles(topic) == ["asyncio"]
    # Both calls are in the credits, and neither of them is an interview.
    usage = await learning.query(
        "SELECT kind, interviews, operation_id FROM credit_ledger WHERE workspace_id = :id", id=UUID(personal)
    )
    assert [tuple(row) for row in usage] == [("model_usage", 0, None)] * 2
    assert await learning.reports.counters(personal) == counters


async def test_topic_of_an_organization_with_a_known_id_is_not_exact(learning: Learning) -> None:
    """Another template can use the same id for another subject."""
    await learning.load(*SOURCES, entry("sql", "postgresql.queries", language="en", level="middle"), version=2)
    owner = await learning.reports.person("alice")
    acme = await learning.reports.organization(owner)
    await learning.reports.allow_self_training(acme, owner)
    topic = {**content()["template"]["topics"][0], "id": "queries", "skill": "Private queue"}
    version_id = await learning.reports.own_version(acme, owner, topics=[topic], custom_questions=[])
    session_id = await learning.end_weak(await learning.reports.started(acme, owner, version_id))

    await learning.match(choose("postgresql.queries"))

    [found] = await learning.topics(owner, session_id, acme)
    assert (found["is_approximate"], titles(found)) == (True, ["sql"])
    assert await learning.demand() == {"organization_templates": 1}


async def test_preferred_format_changes_the_order_and_not_the_links(learning: Learning) -> None:
    robin, boris = await learning.reports.person("robin"), await learning.reports.person("boris")
    session_id = await learning.python_report(robin, "data_structures")
    assert (await robin.request("GET", PREFERENCES)).json() == {"preferred_format": None}
    [topic] = await learning.topics(robin, session_id)
    links = sorted(titles(topic))

    for preferred in ("book", "documentation", "article"):
        body = {"preferred_format": preferred}
        response = await robin.request("PUT", PREFERENCES, json=body)
        assert (response.status_code, response.json()) == (200, body)
        assert (await robin.request("GET", PREFERENCES)).json() == body
        [topic] = await learning.topics(robin, session_id)
        assert topic["sources"][0]["format"] == preferred
        assert sorted(titles(topic)) == links

    assert (await boris.request("GET", PREFERENCES)).json() == {"preferred_format": None}
    for wrong in ({"preferred_format": "video"}, {}):
        assert (await robin.request("PUT", PREFERENCES, json=wrong)).status_code == 422
    await robin.request("PUT", PREFERENCES, json={"preferred_format": None})
    assert (await robin.request("GET", PREFERENCES)).json() == {"preferred_format": None}


async def test_deleted_account_leaves_no_preference_and_no_work(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    await robin.request("PUT", PREFERENCES, json={"preferred_format": "book"})
    await learning.backend_report(robin, "reliability")

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    await learning.match()
    for table in ("source_preferences", "source_match_requests"):
        assert await learning.query(f"SELECT 1 FROM {table}") == []
