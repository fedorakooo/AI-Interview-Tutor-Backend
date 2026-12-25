"""The template of one interview from a pasted text.

The person sees only the topics and nobody checks the rest, so the model decides less here than in a template of an
organization: the server sets every rule of the interview, and questions or bans from the text are not used.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, Final
from uuid import UUID

from contracts.interview import InterviewLanguage, InterviewLevel, TrainingTemplateSnapshot, TrainingTopic

from platform_core.training.application.content import CATALOGUE_DURATION, TemplateContent
from platform_core.training.application.generated_draft import (
    GeneratedDraft,
    GeneratedTexts,
    GeneratedTopic,
    build_content,
)
from platform_core.training.application.interfaces import ChosenTopics
from platform_core.training.application.pasted_text import clean_phrase, clean_phrases
from platform_core.training.domain.errors import UnknownDraftTopicError
from platform_core.training.domain.weights import share_weights

QUESTION_COUNT: Final = 10
# About half of the questions must give evidence, so an interview about one topic does not end after one answer.
EVIDENCE_COUNT: Final = 5
# The catalogue allows no hyphen in an id, so a topic from a text never looks like one of its topics.
TOPIC_ID_PREFIX: Final = "job-"
MAX_PHRASE_LENGTH: Final = 300


def clean_topic_name(name: str) -> str:
    """Return the name that a topic gets in an interview. A topic with an empty name is left out."""
    return clean_phrase(name, 120)


def build_interview_content(
    draft: GeneratedDraft, draft_id: UUID, *, level: InterviewLevel, language: InterviewLanguage
) -> TemplateContent:
    safe = GeneratedDraft(
        is_technical=draft.is_technical,
        title=clean_phrase(draft.title, 200),
        topics=[_clean_topic(topic) for topic in draft.topics],
        question_count=QUESTION_COUNT,
    )
    content = build_content(safe, level=level, language=language, duration_minutes=CATALOGUE_DURATION)
    # The same name in two texts can mean different things, so an id belongs to one draft.
    topics = [
        topic.model_copy(update={"id": f"{TOPIC_ID_PREFIX}{draft_id.hex[:12]}-{number}"})
        for number, topic in enumerate(content.template.topics, start=1)
    ]
    return _with_topics(content, topics)


def build_chosen_content(
    request: ChosenTopics, texts: Iterable[GeneratedTexts], draft_id: UUID
) -> tuple[TemplateContent, dict[str, Mapping[str, Any]]]:
    """Return the content and the reasons by the id of the topic.

    The names, the order and the weights come from the request. A topic that the model left out stays without its texts.
    """
    written = {item.topic_number: item for item in texts}
    topics = []
    reasons: dict[str, Mapping[str, Any]] = {}
    for number, topic in enumerate(request.topics, start=1):
        words = written.get(number) or GeneratedTexts(topic_number=number)
        topics.append(GeneratedTopic(skill=topic.name, weight=1, **words.model_dump(exclude={"topic_number"})))
        reasons.setdefault(clean_topic_name(topic.name).casefold(), topic.reason)
    content = build_interview_content(
        GeneratedDraft(is_technical=True, title=request.title, topics=topics),
        draft_id,
        level=request.level,
        language=request.language,
    )
    return content, {topic.id: reasons[topic.skill.casefold()] for topic in content.template.topics}


def keep_topics(content: TemplateContent, topic_ids: Collection[str]) -> TemplateContent:
    """The weights total 100 again. When no required topic is left, the heaviest one becomes required."""
    topics = [topic for topic in content.template.topics if topic.id in topic_ids]
    if not topics or len(topics) != len(set(topic_ids)):
        raise UnknownDraftTopicError()
    weights = share_weights([topic.weight for topic in topics])
    main = None if any(topic.required for topic in topics) else weights.index(max(weights))
    return _with_topics(
        content,
        [
            topic.model_copy(update={"weight": weights[index], "required": topic.required or index == main})
            for index, topic in enumerate(topics)
        ],
    )


def _with_topics(content: TemplateContent, topics: Sequence[TrainingTopic]) -> TemplateContent:
    rules = {
        "min_evidence": min(_divide_up(EVIDENCE_COUNT, len(topics)), 3),
        "max_questions": max(_divide_up(QUESTION_COUNT, len(topics)), 3),
    }
    # A copy is not validated, so the snapshot is built again.
    template = TrainingTemplateSnapshot.model_validate(
        {**content.template.model_dump(), "topics": [{**topic.model_dump(), **rules} for topic in topics]}
    )
    return TemplateContent(title=content.title, description=content.description, template=template)


def _clean_topic(topic: GeneratedTopic) -> GeneratedTopic:
    """A topic that loses its name here is left out later."""
    return GeneratedTopic(
        skill=clean_topic_name(topic.skill),
        what_to_learn=clean_phrase(topic.what_to_learn, MAX_PHRASE_LENGTH),
        required=topic.required,
        weight=topic.weight,
        guidance=clean_phrase(topic.guidance, MAX_PHRASE_LENGTH),
        strong_signals=clean_phrases(topic.strong_signals, MAX_PHRASE_LENGTH),
        weak_signals=clean_phrases(topic.weak_signals, MAX_PHRASE_LENGTH),
        must_cover=clean_phrases(topic.must_cover, MAX_PHRASE_LENGTH),
    )


def _divide_up(total: int, parts: int) -> int:
    return -(-total // parts)
