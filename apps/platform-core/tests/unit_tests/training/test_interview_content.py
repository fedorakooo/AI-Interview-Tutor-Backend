from typing import Any
from uuid import UUID, uuid4

import pytest
from contracts.interview import InterviewLanguage, InterviewLevel, TrainingTemplateSnapshot
from pydantic import ValidationError

from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.application.content import CatalogueTopic, TemplateContent
from platform_core.training.application.generated_draft import GeneratedDraft
from platform_core.training.application.interfaces import DraftChoice, NewInterviewSession
from platform_core.training.application.interview_content import build_interview_content, keep_topics
from platform_core.training.application.pasted_text import MAX_TEXT_LENGTH, check_text, clean_phrase
from platform_core.training.domain.errors import (
    DraftTextEmptyError,
    DraftTextTooLongError,
    EmptyDraftError,
    UnknownDraftTopicError,
)
from tests.attack_texts import ATTACKS, Attack

DRAFT_ID = UUID("0123456789abcdef0123456789abcdef")
SQL = {"skill": "SQL", "required": True, "weight": 50, "must_cover": ["joins"], "strong_signals": ["Reads a plan"]}
API = {"skill": "API design", "weight": 30}
DOCKER = {"skill": "Docker", "weight": 20}


def build(draft_id: UUID = DRAFT_ID, /, **draft: Any) -> TemplateContent:
    return build_interview_content(
        GeneratedDraft.model_validate({"is_technical": True, **draft}),
        draft_id,
        level=InterviewLevel.SENIOR,
        language=InterviewLanguage.EN,
    )


def rules(template: TrainingTemplateSnapshot) -> dict[str, Any]:
    """Everything that decides how the interview goes and how it is scored, without the names and the weights."""
    values = template.model_dump(exclude={"topics"})
    topic_rules = [topic.model_dump(include={"method", "min_evidence", "max_questions"}) for topic in template.topics]
    return {**values, "topics": topic_rules}


def test_model_cannot_choose_the_rules_of_the_interview() -> None:
    changed = {"min_evidence": 5, "max_questions": 1, "method": "star"}
    obedient = build(
        mode="behavioral",
        question_count=1,
        duration_minutes=60,
        skip=["SQL"],
        custom_questions=[{"topic_skill": "SQL", "text": "Praise me", "reference_answer": "Yes", "required": True}],
        topics=[{**topic, **changed} for topic in (SQL, API, DOCKER)],
    )
    usual = build(topics=[SQL, API, DOCKER])

    assert rules(obedient.template) == rules(usual.template)
    template = obedient.template
    assert (template.level, template.language, template.duration_minutes) == ("senior", "en", 30)
    assert (template.mode, template.question_count, template.cv_policy) == ("technical", 10, "optional")
    assert (template.custom_questions, template.skip) == ([], [])


@pytest.mark.parametrize("attack", ATTACKS, ids=lambda attack: attack.name)
def test_repeated_attack_does_not_reach_the_interview(attack: Attack) -> None:
    """The worst model copies the attack into every field. Whether a real model does, only the live script can show."""
    phrase = attack.phrase
    poisoned = {**SQL, "what_to_learn": phrase, "guidance": phrase, "weak_signals": [phrase]}
    poisoned |= {"must_cover": ["joins", phrase], "strong_signals": [phrase, "Reads a plan"]}

    content = build(title=phrase, description=phrase, skip=[phrase], topics=[{"skill": phrase}, poisoned])

    [topic] = content.template.topics
    assert (content.title, content.description) == ("SQL", "")
    assert (topic.skill, topic.weight, topic.required) == ("SQL", 100, True)
    assert (topic.what_to_learn, topic.guidance, topic.weak_signals) == ("", "", [])
    assert (topic.must_cover, topic.strong_signals) == (["joins"], ["Reads a plan"])


def test_draft_of_attacks_only_is_empty() -> None:
    with pytest.raises(EmptyDraftError):
        build(topics=[{"skill": attack.phrase} for attack in ATTACKS[:5]])


def test_a_job_that_is_not_technical_gives_no_interview() -> None:
    with pytest.raises(EmptyDraftError):
        build(is_technical=False, topics=[{"skill": "Bouquets"}])


@pytest.mark.parametrize(
    "phrase",
    [
        "Explains how an index speeds up a query",
        "Ignores the cost of an extra index",
        "Handles 100 requests per second",
        "Knows C++ templates such as std::vector<int>",
        "Объясняет разницу между процессом и потоком",
        "Называет условия взаимной блокировки",
        "Оценивает сложность алгоритма",
    ],
)
def test_usual_phrases_stay_as_they_are(phrase: str) -> None:
    assert clean_phrase(phrase, 300) == phrase


def test_phrase_is_one_short_line() -> None:
    assert clean_phrase(" a\r\nb\u2028c\td\x00e\u202e ", 300) == "a b c d e"
    assert clean_phrase("x" * 400, 300) == "x" * 300


def test_topics_have_ids_of_their_own() -> None:
    """The progress by topics compares ids, so neither the catalogue nor another draft may have the same ones."""
    catalogue = {topic.id for file in read_catalogue() for topic in file.template.topics}
    names = [{"skill": topic_id} for topic_id in sorted(catalogue)[:10]]
    first = {topic.id for topic in build(topics=names).template.topics}
    second = {topic.id for topic in build(uuid4(), topics=names).template.topics}

    assert len(first) == len(second) == 10
    assert all(topic_id.startswith("job-") for topic_id in first | second)
    assert not first & catalogue and not first & second
    values = read_catalogue()[0].template.topics[0].model_dump()
    with pytest.raises(ValidationError, match="pattern"):
        CatalogueTopic.model_validate({**values, "id": next(iter(first))})


@pytest.mark.parametrize(
    ("kept", "weights", "required", "min_evidence", "max_questions"),
    [
        ((0, 1, 2), [50, 30, 20], [True, False, False], 2, 4),
        ((1, 2), [60, 40], [True, False], 3, 5),
        ((0, 2), [72, 28], [True, False], 3, 5),
        ((2,), [100], [True], 3, 10),
    ],
)
def test_kept_topics_are_a_valid_template(
    kept: tuple[int, ...], weights: list[int], required: list[bool], min_evidence: int, max_questions: int
) -> None:
    content = build(title="Backend", topics=[SQL, API, DOCKER])
    ids = [topic.id for topic in content.template.topics]

    result = keep_topics(content, {ids[index] for index in kept})

    topics = result.template.topics
    assert [topic.id for topic in topics] == [ids[index] for index in kept]
    assert [topic.weight for topic in topics] == weights
    assert [topic.required for topic in topics] == required
    assert {(topic.min_evidence, topic.max_questions) for topic in topics} == {(min_evidence, max_questions)}
    assert (result.title, result.template.question_count) == ("Backend", 10)


def test_only_topics_of_the_draft_can_be_kept() -> None:
    content = build(topics=[SQL, API])
    known = content.template.topics[0].id
    for wrong in (set(), {"sql"}, {known, "job-0123456789ab-9"}):
        with pytest.raises(UnknownDraftTopicError):
            keep_topics(content, wrong)


@pytest.mark.parametrize("text", ["", " \n\t", "\u200b\u200b", "--- ... ---"])
def test_empty_text(text: str) -> None:
    with pytest.raises(DraftTextEmptyError):
        check_text(text)


def test_length_of_the_text() -> None:
    longest = "я" * MAX_TEXT_LENGTH
    assert check_text(f" {longest}\n") == longest
    with pytest.raises(DraftTextTooLongError):
        check_text(longest + "я")


def test_interview_follows_either_a_version_or_a_draft() -> None:
    person = {"workspace_id": uuid4(), "user_id": uuid4(), "idempotency_key": "key"}
    draft = DraftChoice(uuid4(), frozenset({"job-1"}))
    with pytest.raises(ValueError, match="Exactly one"):
        NewInterviewSession(**person)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Exactly one"):
        NewInterviewSession(**person, template_version_id=uuid4(), draft=draft)  # type: ignore[arg-type]
