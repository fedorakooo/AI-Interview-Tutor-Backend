from collections.abc import AsyncIterator, Collection
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest_asyncio
from ai_providers.testing import FakeAiModels
from contracts.interview import InterviewLanguage, InterviewLevel

from platform_core.learning.catalogue_file import CatalogueSource, SourceCatalogue
from platform_core.learning.entities import LinkResult, SourceFormat
from platform_core.learning.interfaces import ILinkProbe
from platform_core.learning.links import CheckLinks
from platform_core.learning.loading import LoadSources
from platform_core.learning.matching import MatchTopics, RequestMatches
from platform_core.learning.topic_matcher import AiTopicMatcher
from platform_core.learning.unit_of_work import LearningUnitOfWork
from platform_core.training.application.generated_draft import GeneratedDraft, GeneratedTopic
from platform_core.training.application.interview_content import build_interview_content
from platform_core.training.domain.interview_draft import InterviewDraft
from tests.integration_tests.assessment.conftest import (  # noqa: F401
    WEAK,
    Reports,
    completed,
    draft_models,
    reports,
)
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.test_sessions import CHOICE

DATA_STRUCTURES, CONCURRENCY = "python.data_structures", "python.concurrency"


def entry(path: str, *topics: str, **changes: Any) -> CatalogueSource:
    values: dict[str, Any] = {
        "url": f"https://docs.example.org/{path}",
        "title": path,
        "format": SourceFormat.ARTICLE,
        "level": InterviewLevel.JUNIOR,
        "language": InterviewLanguage.RU,
        "topics": frozenset(topics),
    }
    return CatalogueSource.model_validate({**values, **changes})


SOURCES = [
    entry("lists-article", DATA_STRUCTURES),
    entry("lists-book", DATA_STRUCTURES, format=SourceFormat.BOOK),
    entry("lists-docs", DATA_STRUCTURES, format=SourceFormat.DOCUMENTATION),
    entry("lists-senior", DATA_STRUCTURES, level=InterviewLevel.SENIOR),
    entry("lists-english", DATA_STRUCTURES, language=InterviewLanguage.EN),
    entry("asyncio", CONCURRENCY),
]


class FakeProbe(ILinkProbe):
    """Opens every link except the ones with another result."""

    def __init__(self) -> None:
        self.results: dict[str, LinkResult] = {}
        self.default = LinkResult.AVAILABLE
        self.urls: list[str] = []

    async def check(self, url: str, allowed_hosts: Collection[str]) -> LinkResult:
        assert set(allowed_hosts) == {"docs.example.org"}
        self.urls.append(url)
        return self.results.get(url, self.default)


class Learning:
    """The background steps run only when a test calls them, with the clock of the reports."""

    def __init__(self, reports: Reports) -> None:  # noqa: F811
        self.reports = reports
        self.probe = FakeProbe()
        self.check_links = CheckLinks(self.unit_of_work, self.probe, reports.clock)

    def unit_of_work(self) -> LearningUnitOfWork:
        return LearningUnitOfWork(self.reports.session_factory)

    async def query(self, statement: str, **parameters: Any) -> list[Any]:
        return await self.reports.query(statement, **parameters)

    async def load(self, *sources: CatalogueSource, version: int = 1) -> None:
        catalogue = SourceCatalogue(version=version, sources=list(sources))
        await LoadSources(self.unit_of_work, lambda: catalogue, self.reports.clock)()

    def matcher(self, *replies: Any) -> MatchTopics:
        """The step with a model that gives these replies and fails the test when it is asked once more."""
        matcher = AiTopicMatcher(FakeAiModels(list(replies)), 5)
        return MatchTopics(self.unit_of_work, matcher, self.reports.usage, self.reports.clock)

    async def match(self, *replies: Any) -> None:
        step = self.matcher(*replies)
        while await step():
            pass

    async def finish(self, session_id: str) -> None:
        async with self.unit_of_work() as uow:
            await RequestMatches(LearningUnitOfWork.sharing, self.reports.clock).record(completed(session_id), uow)

    async def end_weak(self, session_id: str, *topics: str) -> str:
        """End the interview with weak answers about these topics, or about all."""
        await self.reports.conduct(session_id, dict.fromkeys(topics, WEAK) if topics else WEAK)
        await self.reports.deliver(completed(session_id))
        assert await self.reports.collect()
        await self.finish(session_id)
        return session_id

    async def python_report(self, person: Session, *topics: str) -> str:
        return await self.end_weak(await self.reports.interview(person), *topics)

    async def backend_report(self, person: Session, *topics: str) -> str:
        """The catalogue of these tests has no topic of this template."""
        workspace_id = await self.reports.personal(person)
        version_id = await self.reports.system_version(workspace_id, person, "backend_developer")
        return await self.end_weak(await self.reports.started(workspace_id, person, version_id, **CHOICE), *topics)

    async def pasted_report(self, person: Session, title: str) -> str:
        """Start from a stored draft, as after the call of the model that reads a pasted text."""
        workspace_id, draft_id, now = await self.reports.personal(person), uuid4(), self.reports.now
        topic = GeneratedTopic(skill=title, required=True, weight=1)
        generated = GeneratedDraft(is_technical=True, title="Pasted", topics=[topic])
        content = build_interview_content(
            generated, draft_id, level=InterviewLevel.JUNIOR, language=InterviewLanguage.RU
        )
        async with self.reports.unit_of_work() as uow:
            await uow.interview_drafts.add(
                InterviewDraft(
                    id=draft_id,
                    workspace_id=UUID(workspace_id),
                    user_id=person.user_id,
                    content=content,
                    created_at=now,
                    expires_at=now + timedelta(days=1),
                )
            )
        response = await person.request(
            "POST",
            f"/workspaces/{workspace_id}/interview-drafts/{draft_id}/interview-session",
            json={"topic_ids": [topic.id for topic in content.template.topics]},
            headers={"Idempotency-Key": uuid4().hex},
        )
        assert response.status_code == 201, response.text
        return await self.end_weak(str(response.json()["id"]))

    async def read(self, person: Session, session_id: str, workspace_id: str | None = None) -> httpx.Response:
        workspace_id = workspace_id or await self.reports.personal(person)
        return await person.request("GET", f"/workspaces/{workspace_id}/interview-sessions/{session_id}/sources")

    async def topics(self, person: Session, session_id: str, workspace_id: str | None = None) -> list[dict[str, Any]]:
        response = await self.read(person, session_id, workspace_id)
        assert response.status_code == 200, response.text
        topics: list[dict[str, Any]] = response.json()["topics"]
        return topics

    async def demand(self) -> dict[str, int]:
        rows = await self.query("SELECT topic_key, reports FROM source_demand")
        return {row.topic_key: row.reports for row in rows}


def choose(topic_id: str | None, number: int = 1) -> dict[str, Any]:
    return {"matches": [{"topic_number": number, "catalogue_topic_id": topic_id}]}


def titles(topic: dict[str, Any]) -> list[str]:
    return [item["title"] for item in topic["sources"]]


@pytest_asyncio.fixture
async def learning(reports: Reports) -> AsyncIterator[Learning]:  # noqa: F811
    """The catalogue does not depend on the people, so the clean-up of the users leaves it."""
    learning = Learning(reports)
    await learning.query("TRUNCATE sources, source_demand CASCADE")
    await learning.load(*SOURCES)
    yield learning
    await learning.query("TRUNCATE sources, source_demand CASCADE")
