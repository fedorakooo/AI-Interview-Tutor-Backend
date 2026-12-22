"""Checks the form of the source catalogue. Only a person can check that a link is useful."""

from typing import Any

import pytest
from pydantic import ValidationError
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.learning.addresses import get_public_host
from platform_core.learning.catalogue_file import SourceCatalogue, read_source_catalogue
from platform_core.training.adapters.catalogue_files import read_catalogue

CATALOGUE = read_source_catalogue()
TOPICS = {topic for item in CATALOGUE.sources for topic in item.topics}


def entry(**changes: Any) -> dict[str, Any]:
    return {
        "url": "https://docs.example.org/page",
        "title": "Page",
        "format": "article",
        "level": "junior",
        "language": "en",
        "topics": ["python.testing"],
        **changes,
    }


def test_catalogue_covers_from_five_to_ten_existing_topics() -> None:
    known = {f"{file.key}.{topic.id}" for file in read_catalogue() for topic in file.template.topics}
    assert known >= TOPICS
    assert 5 <= len(TOPICS) <= 10


@pytest.mark.parametrize("topic", sorted(TOPICS))
@pytest.mark.parametrize("language", InterviewLanguage)
def test_every_level_of_a_topic_has_a_source(topic: str, language: InterviewLanguage) -> None:
    """A source for juniors suits the higher levels too."""
    assert any(
        topic in item.topics and (item.level, item.language) == (InterviewLevel.JUNIOR, language)
        for item in CATALOGUE.sources
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://docs.example.org/page",
        "file:///etc/passwd",
        "https://localhost/page",
        "https://platform-core/page",
        "https://127.0.0.1/page",
        "https://127.1/page",
        "https://2130706433/page",
        "https://[::1]/page",
        "https://user:secret@docs.example.org/page",
        "https://docs.example.org:8443/page",
        "https://docs.example.org:port/page",
    ],
)
def test_only_a_public_https_address_is_accepted(url: str) -> None:
    with pytest.raises(ValueError):
        get_public_host(url)
    with pytest.raises(ValidationError):
        SourceCatalogue.model_validate({"version": 1, "sources": [entry(url=url)]})


@pytest.mark.parametrize(
    "sources",
    [
        [],
        [entry(), entry()],
        [entry(topics=[])],
        [entry(topics=["testing"])],
        [entry(format="video")],
        [entry(adress="a typo")],
    ],
)
def test_wrong_file_is_refused(sources: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        SourceCatalogue.model_validate({"version": 1, "sources": sources})
