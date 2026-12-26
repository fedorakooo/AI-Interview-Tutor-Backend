import re
from collections.abc import Iterable
from typing import cast, get_args

from contracts.assessment import AssessmentMode, CustomQuestion, FocusMethod
from contracts.interview import (
    InterviewLanguage,
    InterviewLevel,
    TrainingDuration,
    TrainingTemplateSnapshot,
    TrainingTopic,
)
from pydantic import BaseModel, Field

from platform_core.training.application.content import TemplateContent, required_evidence
from platform_core.training.application.pasted_text import clean_phrase, clean_phrases
from platform_core.training.domain.errors import EmptyDraftError
from platform_core.training.domain.weights import share_weights

MAX_GENERATED_TOPICS = 10
# With ten required topics, the evidence still fits into the 30 questions that a template can have.
MAX_GENERATED_EVIDENCE = 3


class GeneratedTopic(BaseModel):
    skill: str
    what_to_learn: str = ""
    required: bool = False
    weight: int = 1
    guidance: str = ""
    method: FocusMethod = FocusMethod.QUESTIONS
    strong_signals: list[str] = Field(default_factory=list)
    weak_signals: list[str] = Field(default_factory=list)
    must_cover: list[str] = Field(default_factory=list)
    min_evidence: int = 1
    max_questions: int = 3


class GeneratedTexts(BaseModel):
    """What a model writes about a topic that is chosen already. ``topic_number`` starts with 1."""

    topic_number: int
    what_to_learn: str = ""
    guidance: str = ""
    strong_signals: list[str] = Field(default_factory=list)
    weak_signals: list[str] = Field(default_factory=list)
    must_cover: list[str] = Field(default_factory=list)


class GeneratedQuestion(BaseModel):
    topic_skill: str
    text: str
    reference_answer: str | None = None
    required: bool = False


class GeneratedDraft(BaseModel):
    """The output schema of the model. The first field makes it decide about the subject before it writes topics."""

    is_technical: bool = Field(
        description="Whether the work or the subject of the text needs knowledge of software, data, computers, "
        "networks, electronics or another field of engineering. The design of user interfaces counts. False when there is "
        "no such subject."
    )
    title: str = ""
    description: str = ""
    mode: AssessmentMode = AssessmentMode.TECHNICAL
    question_count: int = 10
    duration_minutes: int = Field(default=30, description="15, 30, 45 or 60")
    topics: list[GeneratedTopic] = Field(default_factory=list)
    skip: list[str] = Field(default_factory=list)
    custom_questions: list[GeneratedQuestion] = Field(default_factory=list)


def clean_topic(topic: GeneratedTopic, limit: int) -> GeneratedTopic:
    """Drop the texts that talk to a model. A topic that loses its name here is left out later."""
    return topic.model_copy(
        update={
            "skill": clean_phrase(topic.skill, 120),
            "what_to_learn": clean_phrase(topic.what_to_learn, limit),
            "guidance": clean_phrase(topic.guidance, limit),
            "strong_signals": clean_phrases(topic.strong_signals, limit),
            "weak_signals": clean_phrases(topic.weak_signals, limit),
            "must_cover": clean_phrases(topic.must_cover, limit),
        }
    )


def clean_draft(draft: GeneratedDraft) -> GeneratedDraft:
    """For a template that a person reviews: the questions and the rules stay, because the person sees and edits them."""
    return draft.model_copy(
        update={
            "title": clean_phrase(draft.title, 200),
            "description": clean_phrase(draft.description, 2000),
            "topics": [clean_topic(topic, 1000) for topic in draft.topics],
            # A question finds its topic by the name, so both names are cleaned.
            "custom_questions": [
                question.model_copy(update={"topic_skill": clean_phrase(question.topic_skill, 120)})
                for question in draft.custom_questions
            ],
        }
    )


def build_content(
    draft: GeneratedDraft,
    *,
    level: InterviewLevel,
    language: InterviewLanguage,
    duration_minutes: TrainingDuration | None,
) -> TemplateContent:
    """The level and the language come from the person, and so does the duration when it is set."""
    found = _unique_topics(draft.topics)
    if not draft.is_technical or not found:
        raise EmptyDraftError()
    ids = _topic_ids(found)
    weights = share_weights([topic.weight for topic in found.values()])
    # The template needs a required topic. When the model names none, it is the heaviest one.
    main = None if any(topic.required for topic in found.values()) else weights.index(max(weights))
    topics = [
        _to_topic(topic, ids[name], weights[index], required=topic.required or index == main)
        for index, (name, topic) in enumerate(found.items())
    ]
    questions = [
        CustomQuestion(
            focus_id=ids[_name(question.topic_skill)],
            text=_cut(question.text, 1000),
            reference_answer=_cut(question.reference_answer or "", 2000) or None,
            required=question.required,
        )
        for question in draft.custom_questions
        if _cut(question.text, 1000) and _name(question.topic_skill) in ids
    ]
    return TemplateContent(
        title=_cut(draft.title, 200) or topics[0].skill,
        description=_cut(draft.description, 2000),
        template=TrainingTemplateSnapshot(
            level=level,
            language=language,
            duration_minutes=duration_minutes or closest_duration(draft.duration_minutes),
            mode=draft.mode,
            question_count=_limit(draft.question_count, max(len(topics), required_evidence(topics)), 30),
            topics=topics,
            skip=_texts(draft.skip, 20),
            custom_questions=questions[:20],
        ),
    )


def closest_duration(minutes: int) -> TrainingDuration:
    return cast(TrainingDuration, min(get_args(TrainingDuration), key=lambda allowed: abs(allowed - minutes)))


def _to_topic(topic: GeneratedTopic, topic_id: str, weight: int, *, required: bool) -> TrainingTopic:
    max_questions = _limit(topic.max_questions, 1, 10)
    return TrainingTopic(
        id=topic_id,
        skill=_cut(topic.skill, 120),
        required=required,
        weight=weight,
        what_to_learn=_cut(topic.what_to_learn, 1000),
        guidance=_cut(topic.guidance, 1000),
        method=topic.method,
        strong_signals=_texts(topic.strong_signals, 10),
        weak_signals=_texts(topic.weak_signals, 10),
        must_cover=_texts(topic.must_cover, 10),
        min_evidence=_limit(topic.min_evidence, 1, min(MAX_GENERATED_EVIDENCE, max_questions)),
        max_questions=max_questions,
    )


def _unique_topics(topics: Iterable[GeneratedTopic]) -> dict[str, GeneratedTopic]:
    found: dict[str, GeneratedTopic] = {}
    for topic in topics:
        if _name(topic.skill) and len(found) < MAX_GENERATED_TOPICS:
            found.setdefault(_name(topic.skill), topic)
    return found


def _topic_ids(topics: dict[str, GeneratedTopic]) -> dict[str, str]:
    """Names without Latin letters all give the same id, so the repeated ones get a number."""
    ids: dict[str, str] = {}
    for name, topic in topics.items():
        base = candidate = _slug(topic.skill)
        number = 1
        while candidate in ids.values():
            number += 1
            candidate = f"{base}_{number}"
        ids[name] = candidate
    return ids


def _slug(skill: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", skill.lower()).strip("_")[:48] or "focus"


def _name(skill: str) -> str:
    return _cut(skill, 120).casefold()


def _texts(items: Iterable[str], limit: int) -> list[str]:
    return list(dict.fromkeys(text for item in items if (text := _cut(item, 300))))[:limit]


def _cut(text: str, limit: int) -> str:
    # PostgreSQL cannot store the NUL character.
    return text.replace("\x00", "").strip()[:limit].strip()


def _limit(value: int, lowest: int, highest: int) -> int:
    return min(max(value, lowest), highest)
