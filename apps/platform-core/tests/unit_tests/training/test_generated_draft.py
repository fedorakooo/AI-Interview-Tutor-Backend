import pytest
from contracts.interview import InterviewLanguage, InterviewLevel, TrainingDuration
from pydantic import ValidationError

from platform_core.training.application.content import TemplateContent, check_evidence_fits
from platform_core.training.application.generated_draft import GeneratedDraft, build_content, find_closest_duration
from platform_core.training.domain.errors import EmptyDraftError


def build(chosen: TrainingDuration | None = None, /, **draft: object) -> TemplateContent:
    return build_content(
        GeneratedDraft.model_validate({"is_technical": True, **draft}),
        level=InterviewLevel.MIDDLE,
        language=InterviewLanguage.RU,
        duration_minutes=chosen,
    )


def test_wrong_values_of_a_model_become_a_valid_template() -> None:
    content = build(
        title="  ",
        question_count=500,
        topics=[
            {
                "skill": "Базы данных",
                "weight": 3,
                "max_questions": 99,
                "min_evidence": 99,
                "must_cover": ["a", "a", " "],
            },
            {"skill": "Сети", "weight": -1, "guidance": "x" * 5000},
            {"skill": "сети "},
            {"skill": " "},
        ],
        custom_questions=[
            {"topic_skill": "СЕТИ", "text": "Что такое DNS?", "reference_answer": " "},
            {"topic_skill": "Неизвестно", "text": "Лишний вопрос"},
        ],
    )
    template = content.template
    assert content.title == "Базы данных"
    assert [topic.skill for topic in template.topics] == ["Базы данных", "Сети"]
    assert sum(topic.weight for topic in template.topics) == 100
    assert len({topic.id for topic in template.topics}) == 2
    # No topic was required, so the heaviest one is.
    assert [topic.required for topic in template.topics] == [True, False]
    assert (template.topics[0].max_questions, template.topics[0].must_cover) == (10, ["a"])
    assert template.question_count == 30
    [question] = template.custom_questions
    assert (question.focus_id, question.reference_answer) == (template.topics[1].id, None)


def test_choices_of_the_person_win_over_the_model() -> None:
    template = build(60, duration_minutes=15, topics=[{"skill": "SQL", "required": True}]).template
    assert (template.level, template.language, template.duration_minutes) == ("middle", "ru", 60)


@pytest.mark.parametrize(("minutes", "expected"), [(0, 15), (20, 15), (25, 30), (45, 45), (50, 45), (600, 60)])
def test_duration_is_one_of_the_allowed(minutes: int, expected: int) -> None:
    assert find_closest_duration(minutes) == expected


def test_no_more_than_ten_topics() -> None:
    template = build(topics=[{"skill": f"Topic {number}"} for number in range(25)]).template
    assert len(template.topics) == 10


def test_text_without_topics_gives_no_draft() -> None:
    with pytest.raises(EmptyDraftError):
        build(title="A recipe", topics=[{"skill": "  "}])


def test_topics_of_a_subject_that_is_not_technical_give_no_draft() -> None:
    with pytest.raises(EmptyDraftError):
        build(is_technical=False, title="Florist", topics=[{"skill": "Bouquets", "required": True}])


def test_a_model_must_say_whether_the_subject_is_technical_before_anything_else() -> None:
    schema = GeneratedDraft.model_json_schema()
    assert "is_technical" in schema["required"]
    assert next(iter(schema["properties"])) == "is_technical"


def test_nul_character_is_removed_from_a_draft_and_refused_from_a_person() -> None:
    content = build(title="A\x00B", topics=[{"skill": "SQL\x00"}])
    assert (content.title, content.template.topics[0].skill) == ("AB", "SQL")
    values = content.model_dump(mode="json")
    with pytest.raises(ValidationError, match="NUL"):
        TemplateContent.model_validate({**values, "description": "a\x00b"})
    # The same characters as ordinary text are harmless.
    assert TemplateContent.model_validate({**values, "description": r"\u0000"}).description == r"\u0000"


def test_generated_template_has_enough_questions_for_its_evidence() -> None:
    topics = [{"skill": f"Topic {number}", "required": True, "min_evidence": 5, "max_questions": 5} for number in "abc"]
    template = build(question_count=4, topics=topics).template
    assert ([topic.min_evidence for topic in template.topics], template.question_count) == ([3, 3, 3], 9)
    check_evidence_fits(template)

    many = [{**topics[0], "skill": f"Topic {number}"} for number in range(10)]
    check_evidence_fits(build(question_count=4, topics=many).template)
