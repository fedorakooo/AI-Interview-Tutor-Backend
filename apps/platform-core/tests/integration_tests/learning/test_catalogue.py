import asyncio
from datetime import timedelta

import pytest

from platform_core.learning.catalogue_file import read_source_catalogue
from platform_core.learning.entities import FAILURES_TO_HIDE, LinkResult
from platform_core.learning.loading import LoadSources
from tests.integration_tests.learning.conftest import SOURCES, Learning, entry, titles

ARTICLE = SOURCES[0]


async def stored(learning: Learning) -> set[str]:
    return {row.title for row in await learning.query("SELECT title FROM sources")}


async def hidden(learning: Learning) -> set[str]:
    return {row.title for row in await learning.query("SELECT title FROM sources WHERE hidden_at IS NOT NULL")}


async def check_all(learning: Learning, days: int) -> None:
    """Run the check as often as its task does, but only on the days that matter."""
    for _ in range(days):
        for _ in range(len(SOURCES) + 1):
            await learning.check_links()
        learning.reports.wait(days=1)


async def hide_article(learning: Learning) -> None:
    learning.probe.results[ARTICLE.url] = LinkResult.UNAVAILABLE
    learning.reports.wait(days=8)
    await check_all(learning, FAILURES_TO_HIDE)
    assert await hidden(learning) == {ARTICLE.title}


async def test_parallel_and_repeated_loads_add_every_entry_once(learning: Learning) -> None:
    await learning.query("TRUNCATE sources CASCADE")
    clock = learning.reports.clock
    await asyncio.gather(*(LoadSources(learning.unit_of_work, read_source_catalogue, clock)() for _ in range(3)))
    await LoadSources(learning.unit_of_work, read_source_catalogue, clock)()

    expected = read_source_catalogue().sources
    [sources] = await learning.query("SELECT count(*) AS found, count(DISTINCT url) AS urls FROM sources")
    assert (sources.found, sources.urls) == (len(expected), len(expected))
    [links] = await learning.query("SELECT count(*) AS found FROM source_topics")
    assert links.found == sum(len(item.topics) for item in expected)


async def test_only_a_higher_version_changes_the_catalogue(
    learning: Learning, caplog: pytest.LogCaptureFixture
) -> None:
    await learning.load(*SOURCES)
    assert "without a new version" not in caplog.text
    await learning.load(entry("ignored", "python.testing"))
    assert "without a new version" in caplog.text
    assert await stored(learning) == {item.title for item in SOURCES}

    await learning.load(ARTICLE, entry("new", "python.testing"), version=2)
    # An instance of the previous release starts later.
    await learning.load(*SOURCES)
    assert await stored(learning) == {ARTICLE.title, "new"}


async def test_one_failure_hides_nothing_and_repeated_ones_hide_the_link(learning: Learning) -> None:
    robin = await learning.reports.person("robin")
    session_id = await learning.python_report(robin, "data_structures")
    learning.probe.results[ARTICLE.url] = LinkResult.UNAVAILABLE
    learning.reports.wait(days=8)

    await check_all(learning, 1)
    assert await hidden(learning) == set()
    await check_all(learning, FAILURES_TO_HIDE - 1)

    assert await hidden(learning) == {ARTICLE.title}
    [topic] = await learning.topics(robin, session_id)
    assert sorted(titles(topic)) == ["lists-book", "lists-docs"]


async def test_hidden_link_waits_for_a_person(learning: Learning) -> None:
    await hide_article(learning)
    learning.probe.results.clear()
    learning.probe.urls.clear()
    learning.reports.wait(days=30)
    await check_all(learning, 1)
    assert ARTICLE.url not in learning.probe.urls
    assert await hidden(learning) == {ARTICLE.title}

    long_ago = (learning.reports.now - timedelta(days=300)).date()
    await learning.load(ARTICLE.model_copy(update={"reviewed_on": long_ago}), *SOURCES[1:], version=2)
    assert await hidden(learning) == {ARTICLE.title}
    today = learning.reports.now.date()
    await learning.load(ARTICLE.model_copy(update={"reviewed_on": today}), *SOURCES[1:], version=3)
    assert await hidden(learning) == set()


async def test_own_loss_of_the_network_hides_nothing(learning: Learning) -> None:
    learning.probe.default = LinkResult.NO_ANSWER
    learning.reports.wait(days=8)
    await check_all(learning, FAILURES_TO_HIDE + 3)
    assert await hidden(learning) == set()


async def test_every_step_opens_at_most_one_link(learning: Learning) -> None:
    await learning.check_links()
    # The first checks are spread over a week, so a new catalogue causes no burst of requests.
    assert learning.probe.urls == []
    learning.reports.wait(days=8)

    assert await learning.check_links() is False
    assert len(learning.probe.urls) == 1
    await check_all(learning, 1)
    assert sorted(learning.probe.urls) == sorted(item.url for item in SOURCES)
