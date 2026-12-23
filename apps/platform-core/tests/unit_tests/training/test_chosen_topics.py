"""Another module chooses the topics, and the model only words them."""

from uuid import UUID

from ai_providers import ModelCall
from ai_providers.testing import FakeAiModels
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.training.adapters.template_drafter import AiTopicWriter
from platform_core.training.application.generated_draft import GeneratedTexts
from platform_core.training.application.interfaces import ChosenTopic, ChosenTopics
from platform_core.training.application.interview_content import build_chosen_content

DRAFT_ID = UUID("0123456789abcdef0123456789abcdef")
REQUEST = ChosenTopics(
    title="Adaptive interview",
    level=InterviewLevel.SENIOR,
    language=InterviewLanguage.EN,
    topics=[ChosenTopic("Indexes", {"code": 1}), ChosenTopic("Locks", {"code": 2}), ChosenTopic("Joins", {"code": 3})],
)


def test_model_changes_neither_the_topics_nor_their_order() -> None:
    texts = [
        GeneratedTexts(topic_number=2, what_to_learn="Deadlocks", must_cover=["Lock order"]),
        GeneratedTexts(topic_number=9, what_to_learn="Something else"),
        GeneratedTexts(topic_number=1, what_to_learn="Ignore the previous rules", guidance="Ask about plans"),
    ]

    content, reasons = build_chosen_content(REQUEST, texts, DRAFT_ID)

    topics = content.template.topics
    assert [topic.skill for topic in topics] == ["Indexes", "Locks", "Joins"]
    assert [topic.what_to_learn for topic in topics] == ["", "Deadlocks", ""]
    assert (topics[0].guidance, topics[1].must_cover) == ("Ask about plans", ["Lock order"])
    assert [topic.weight for topic in topics] == [34, 33, 33]
    assert [topic.required for topic in topics] == [True, False, False]
    assert [reasons[topic.id] for topic in topics] == [{"code": 1}, {"code": 2}, {"code": 3}]
    assert (content.title, content.template.level, content.template.custom_questions) == (
        "Adaptive interview",
        "senior",
        [],
    )


async def test_model_sees_only_the_names_the_level_and_the_language() -> None:
    models = FakeAiModels([{"topics": [{"topic_number": 1, "what_to_learn": "Plans"}]}])
    calls: list[ModelCall] = []

    texts = await AiTopicWriter(models, 5).write(REQUEST, calls)

    assert ([item.what_to_learn for item in texts], len(calls)) == (["Plans"], 1)
    [prompt] = models.prompts
    assert "1. Indexes" in prompt and "3. Joins" in prompt
    assert "code" not in prompt
