import asyncio
from datetime import timedelta

from ai_providers import AiUnavailableError

from platform_core.learning.entities import MATCH_LIFETIME
from tests.integration_tests.learning.conftest import CONCURRENCY, SOURCES, Learning, choose, entry, titles

TABLES = ("sources", "source_topics", "source_matches", "source_match_requests", "source_demand")


async def test_match_of_a_system_topic_serves_everybody(learning: Learning) -> None:
    robin, boris = await learning.reports.person("robin"), await learning.reports.person("boris")
    await learning.backend_report(robin, "reliability")
    await learning.match(choose(CONCURRENCY))

    session_id = await learning.backend_report(boris, "reliability")
    await learning.match()

    [topic] = await learning.topics(boris, session_id)
    assert titles(topic) == ["asyncio"]
    assert await learning.demand() == {"backend_developer.reliability": 2}


async def test_larger_catalogue_is_asked_about_again(learning: Learning) -> None:
    robin, boris = await learning.reports.person("robin"), await learning.reports.person("boris")
    await learning.backend_report(robin, "reliability")
    await learning.match(choose(None))
    await learning.load(*SOURCES, entry("errors", "python.errors_resources"), version=2)

    session_id = await learning.backend_report(boris, "reliability")
    await learning.match(choose("python.errors_resources"))

    [topic] = await learning.topics(boris, session_id)
    assert titles(topic) == ["errors"]


async def test_exact_sources_replace_a_close_topic(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.backend_report(robin, "reliability")
    await learning.match(choose(CONCURRENCY))

    await learning.load(*SOURCES, entry("retries", "backend_developer.reliability"), version=2)

    [topic] = await learning.topics(robin, session_id)
    assert (topic["is_approximate"], titles(topic)) == (False, ["retries"])


async def test_nothing_about_a_pasted_text_is_stored(learning: Learning) -> None:
    secret = "Billing engine of Northwind"
    robin = await learning.reports.person("robin")
    session_id = await learning.pasted_report(robin, secret)

    await learning.match(choose(CONCURRENCY))

    [topic] = await learning.topics(robin, session_id)
    assert (topic["title"], topic["is_approximate"], titles(topic)) == (secret, True, ["asyncio"])
    assert await learning.demand() == {"pasted_texts": 1}
    for table in TABLES:
        rows = await learning.query(f"SELECT CAST(t AS text) AS content FROM {table} t")
        assert not [row for row in rows if "Northwind" in row.content]
    [row] = await learning.query("SELECT CAST(t AS text) AS content FROM source_demand t")
    assert not [value for value in (session_id, str(robin.user_id), topic["topic_id"]) if value in row.content]


async def test_scores_are_awaited(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.reports.interview(robin)
    await learning.finish(session_id)
    await learning.match()
    assert len(await learning.query("SELECT 1 FROM source_match_requests")) == 1

    await learning.end_weak(session_id, "testing")
    learning.reports.wait(minutes=1)
    await learning.match(choose(CONCURRENCY))

    [topic] = await learning.topics(robin, session_id)
    assert titles(topic) == ["asyncio"]


async def test_attempts_end_and_the_demand_is_kept(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.backend_report(robin, "reliability")
    await learning.match(AiUnavailableError())
    assert await learning.demand() == {}

    learning.reports.now += MATCH_LIFETIME + timedelta(minutes=1)
    await learning.match(AiUnavailableError())

    assert await learning.demand() == {"backend_developer.reliability": 1}
    assert await learning.query("SELECT 1 FROM source_match_requests") == []
    assert (await learning.topics(robin, session_id))[0]["sources"] == []


async def test_two_instances_ask_and_count_once(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.backend_report(robin, "reliability")
    # A repeated message adds no second request.
    await learning.finish(session_id)

    steps = [learning.matcher(choose(CONCURRENCY)) for _ in range(2)]
    done = await asyncio.gather(*(step() for step in steps))

    assert sorted(done) == [False, True]
    assert await learning.demand() == {"backend_developer.reliability": 1}


async def test_model_is_not_asked_without_a_catalogue(learning: Learning) -> None:
    await learning.load(entry("english", CONCURRENCY, language="en"), version=2)
    robin = await learning.reports.person("robin")
    session_id = await learning.backend_report(robin, "reliability")

    await learning.match()

    assert (await learning.topics(robin, session_id))[0]["sources"] == []
    assert await learning.demand() == {"backend_developer.reliability": 1}
