"""Checks the form of the system templates. Only an expert can check what they say."""

from collections import Counter

import pytest
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.application.content import CatalogueFile, CatalogueKind, check_evidence_fits
from platform_core.training.domain.errors import TemplateChoiceRequiredError

FILES = read_catalogue()


def test_catalogue_has_enough_specialities_and_technologies() -> None:
    kinds = Counter(file.template.kind for file in FILES)
    assert min(kinds[kind] for kind in CatalogueKind) >= 3
    assert len({file.key for file in FILES}) == len(FILES)


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.key)
@pytest.mark.parametrize("level", InterviewLevel)
@pytest.mark.parametrize("language", InterviewLanguage)
def test_every_choice_gives_a_complete_template(
    file: CatalogueFile, level: InterviewLevel, language: InterviewLanguage
) -> None:
    snapshot = file.template.snapshot_for(level, language)
    assert (snapshot.level, snapshot.language) == (level, language)
    assert sum(topic.weight for topic in snapshot.topics) == 100
    assert len({topic.id for topic in snapshot.topics}) == len(snapshot.topics)
    assert any(topic.required for topic in snapshot.topics)
    check_evidence_fits(snapshot)
    for topic in snapshot.topics:
        assert topic.guidance and topic.must_cover and topic.strong_signals and topic.weak_signals
        has_cyrillic = any("а" <= letter <= "я" for letter in topic.guidance.lower())
        assert has_cyrillic == (language == InterviewLanguage.RU)
    assert "red_flags" not in snapshot.model_dump_json()


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.key)
def test_levels_differ(file: CatalogueFile) -> None:
    for topic in file.template.topics:
        for text in topic.texts.values():
            assert len({item.guidance for item in text.levels.values()}) == len(InterviewLevel)


def test_system_template_needs_a_level_and_a_language() -> None:
    with pytest.raises(TemplateChoiceRequiredError):
        FILES[0].template.snapshot_for(None, InterviewLanguage.EN)
