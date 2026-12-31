import re
from collections.abc import Iterable, Sequence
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

from platform_core.training.application.content import TemplateContent, count_required_evidence
from platform_core.training.application.pasted_text import drop_orders
from platform_core.training.domain.errors import EmptyDraftError
from platform_core.training.domain.weights import choose_required, share_weights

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
        "networks, electronics or another field of engineering. The design of user interfaces counts. False when there "
        "is no such subject."
    )
    title: str = ""
    description: str = ""
    mode: AssessmentMode = AssessmentMode.TECHNICAL
    question_count: int = 10
    duration_minutes: int = Field(default=30, description="15, 30, 45 or 60")
    topics: list[GeneratedTopic] = Field(default_factory=list)
    skip: list[str] = Field(default_factory=list)
    custom_questions: list[GeneratedQuestion] = Field(default_factory=list)


def clean_draft(draft: GeneratedDraft) -> GeneratedDraft:
    """For a template that a person reviews, so only the orders for the interviewer are left out.

    The names, the questions and the rules stay, as the person sees and edits them.
    """
    return draft.model_copy(
        update={
            "description": drop_orders(draft.description),
            "topics": [
                topic.model_copy(
                    update={
                        "what_to_learn": drop_orders(topic.what_to_learn),
                        "guidance": drop_orders(topic.guidance),
                        "strong_signals": _drop_from_each(topic.strong_signals),
                        "weak_signals": _drop_from_each(topic.weak_signals),
                        "must_cover": _drop_from_each(topic.must_cover),
                    }
                )
                for topic in draft.topics
            ],
        }
    )


def _drop_from_each(texts: Sequence[str]) -> list[str]:
    return [kept for text in texts if (kept := drop_orders(text))]


def build_content(
    draft: GeneratedDraft,
    *,
    level: InterviewLevel,
    language: InterviewLanguage,
    duration_minutes: TrainingDuration | None,
) -> TemplateContent:
    """The level and the language come from the person, and so does the duration when it is set."""
    found = _find_unique_topics(draft.topics)
    if not draft.is_technical or not found:
        raise EmptyDraftError()
    ids = _build_topic_ids(found)
    weights = share_weights([topic.weight for topic in found.values()])
    required = choose_required([topic.required for topic in found.values()], weights)
    topics = [
        _to_topic(topic, ids[name], weight, required=is_required)
        for (name, topic), weight, is_required in zip(found.items(), weights, required, strict=True)
    ]
    questions = [
        CustomQuestion(
            focus_id=ids[_normalize_name(question.topic_skill)],
            text=_cut(question.text, 1000),
            reference_answer=_cut(question.reference_answer or "", 2000) or None,
            required=question.required,
        )
        for question in draft.custom_questions
        if _cut(question.text, 1000) and _normalize_name(question.topic_skill) in ids
    ]
    return TemplateContent(
        title=_cut(draft.title, 200) or topics[0].skill,
        description=_cut(draft.description, 2000),
        template=TrainingTemplateSnapshot(
            level=level,
            language=language,
            duration_minutes=duration_minutes or find_closest_duration(draft.duration_minutes),
            mode=draft.mode,
            question_count=_clamp(draft.question_count, max(len(topics), count_required_evidence(topics)), 30),
            topics=topics,
            skip=_clean_texts(draft.skip, 20),
            custom_questions=questions[:20],
        ),
    )


def find_closest_duration(minutes: int) -> TrainingDuration:
    return cast(TrainingDuration, min(get_args(TrainingDuration), key=lambda allowed: abs(allowed - minutes)))


def _to_topic(topic: GeneratedTopic, topic_id: str, weight: int, *, required: bool) -> TrainingTopic:
    max_questions = _clamp(topic.max_questions, 1, 10)
    return TrainingTopic(
        id=topic_id,
        skill=_cut(topic.skill, 120),
        required=required,
        weight=weight,
        what_to_learn=_cut(topic.what_to_learn, 1000),
        guidance=_cut(topic.guidance, 1000),
        method=topic.method,
        strong_signals=_clean_texts(topic.strong_signals, 10),
        weak_signals=_clean_texts(topic.weak_signals, 10),
        must_cover=_clean_texts(topic.must_cover, 10),
        min_evidence=_clamp(topic.min_evidence, 1, min(MAX_GENERATED_EVIDENCE, max_questions)),
        max_questions=max_questions,
    )


def _find_unique_topics(topics: Iterable[GeneratedTopic]) -> dict[str, GeneratedTopic]:
    found: dict[str, GeneratedTopic] = {}
    for topic in topics:
        if _normalize_name(topic.skill) and len(found) < MAX_GENERATED_TOPICS:
            found.setdefault(_normalize_name(topic.skill), topic)
    return found


def _build_topic_ids(topics: dict[str, GeneratedTopic]) -> dict[str, str]:
    """Names without Latin letters all give the same id, so the repeated ones get a number."""
    ids: dict[str, str] = {}
    for name, topic in topics.items():
        base = candidate = _build_slug(topic.skill)
        number = 1
        while candidate in ids.values():
            number += 1
            candidate = f"{base}_{number}"
        ids[name] = candidate
    return ids


def _build_slug(skill: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", skill.lower()).strip("_")[:48] or "focus"


def _normalize_name(skill: str) -> str:
    return _cut(skill, 120).casefold()


def _clean_texts(items: Iterable[str], limit: int) -> list[str]:
    return list(dict.fromkeys(text for item in items if (text := _cut(item, 300))))[:limit]


def _cut(text: str, limit: int) -> str:
    # PostgreSQL cannot store the NUL character.
    return text.replace("\x00", "").strip()[:limit].strip()


def _clamp(value: int, lowest: int, highest: int) -> int:
    return min(max(value, lowest), highest)
