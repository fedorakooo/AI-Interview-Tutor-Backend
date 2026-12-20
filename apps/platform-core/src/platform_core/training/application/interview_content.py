"""The template of one interview from a pasted text.

The person sees only the topics and nobody checks the rest, so the model decides less here than in a template of an
organization: the server sets every rule of the interview, and questions or bans from the text are not used.
"""

from collections.abc import Collection, Sequence
from typing import Final
from uuid import UUID

from shared_models.interview import InterviewLanguage, InterviewLevel, TrainingTemplateSnapshot, TrainingTopic

from platform_core.training.application.content import CATALOGUE_DURATION, TemplateContent
from platform_core.training.application.generated_draft import GeneratedDraft, GeneratedTopic, build_content
from platform_core.training.application.pasted_text import clean_phrase, clean_phrases
from platform_core.training.domain.errors import UnknownDraftTopicError
from platform_core.training.domain.weights import share_weights

QUESTION_COUNT: Final = 10
# About half of the questions must give evidence, so an interview about one topic does not end after one answer.
EVIDENCE_COUNT: Final = 5
# The catalogue allows no hyphen in an id, so a topic from a text never looks like one of its topics.
TOPIC_ID_PREFIX: Final = "job-"
MAX_PHRASE_LENGTH: Final = 300


def build_interview_content(
    draft: GeneratedDraft, draft_id: UUID, *, level: InterviewLevel, language: InterviewLanguage
) -> TemplateContent:
    safe = GeneratedDraft(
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
        skill=clean_phrase(topic.skill, 120),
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
