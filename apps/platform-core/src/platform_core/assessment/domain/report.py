import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from platform_core.assessment.domain.errors import InconsistentResultError
from platform_core.assessment.domain.leaks import PHRASE_WORDS, has_internal_marker, has_reference_answer, repeats_words
from platform_core.assessment.domain.links import has_link
from platform_core.assessment.domain.scoring import Topic, TopicScore, Verdict, compute_verdict
from platform_core.assessment.domain.session_result import Evidence, EvidenceLevel, SessionResult

SUMMARIES: Final = {
    "en": (
        "What went well: {strengths}.",
        "What is worth preparing further: {growth}.",
    ),
    "ru": (
        "Что получилось хорошо: {strengths}.",
        "Что стоит подтянуть: {growth}.",
    ),
}
QUOTATION: Final = re.compile(r"«([^«»]+)»|“([^“”]+)”|„([^„“]+)“|\"([^\"]+)\"")


@dataclass(frozen=True, kw_only=True)
class TopicEvidence:
    """One assessed answer. A skipped one has no quotes, because its text is a standard phrase.

    ``is_assisted`` marks an answer after a hint. ``reasoning`` is empty when it repeated a reference answer.
    """

    answer_seq: int
    level: EvidenceLevel
    quotes: tuple[str, ...] = field(repr=False)
    reasoning: str = field(repr=False)
    is_assisted: bool
    is_skipped: bool


@dataclass(frozen=True, kw_only=True)
class TopicDetails:
    topic_id: str
    covered: tuple[str, ...]
    missed: tuple[str, ...]
    evidence: tuple[TopicEvidence, ...] = field(repr=False)
    explanation: str | None = field(default=None, repr=False)
    improvement: str | None = field(default=None, repr=False)

    @property
    def points(self) -> tuple[str, ...]:
        """What the template expects, whether the person has said it or not."""
        return self.covered + self.missed


@dataclass(frozen=True)
class TopicText:
    explanation: str = field(repr=False)
    improvement: str = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class ReportTexts:
    """Texts of a model. They are not trusted until ``find_problem`` finds nothing."""

    summary: str = field(repr=False)
    topics: Mapping[str, TopicText] = field(repr=False)
    prompt_version: str
    model: str


@dataclass(frozen=True, kw_only=True)
class ReportDetails:
    """``summary`` follows from the verdicts until a model has written a better one.

    ``prompt_version`` and ``model`` are empty while the report has no texts of a model.
    """

    summary: str = field(repr=False)
    topics: tuple[TopicDetails, ...] = field(repr=False)
    prompt_version: str | None = None
    model: str | None = None

    @property
    def topics_with_evidence(self) -> tuple[TopicDetails, ...]:
        """Only these topics get texts. About the others there is nothing to say."""
        return tuple(item for item in self.topics if item.evidence)

    @property
    def quotes(self) -> list[str]:
        return [quote for topic in self.topics for item in topic.evidence for quote in item.quotes]

    def find_problem(self, texts: ReportTexts, reference_answers: Sequence[str]) -> str | None:
        """Return why the texts must not be shown."""
        if texts.topics.keys() != {item.topic_id for item in self.topics_with_evidence}:
            return "wrong_topics"
        parts = [texts.summary]
        for topic in texts.topics.values():
            parts += [topic.explanation, topic.improvement]
        quotes = self.quotes
        if any(has_internal_marker(part) or has_reference_answer(part, reference_answers, quotes) for part in parts):
            return "leak"
        if any(_has_invented_quote(part, quotes) for part in parts):
            return "invented_quote"
        return None

    def with_texts(self, texts: ReportTexts) -> "ReportDetails":
        """A text with a link is left out alone, because the pattern of a link can also match a technical name."""
        topics = tuple(
            (
                replace(item, explanation=_without_link(text.explanation), improvement=_without_link(text.improvement))
                if (text := texts.topics.get(item.topic_id))
                else item
            )
            for item in self.topics
        )
        return ReportDetails(
            summary=_without_link(texts.summary) or self.summary,
            topics=topics,
            prompt_version=texts.prompt_version,
            model=texts.model,
        )


def without_quotes(text: str | None, quotes: Sequence[str]) -> str | None:
    """Return the text for a reader who may not see the answers, or None when it repeats the person."""
    if not text or repeats_words(text, quotes) or _find_quotations(text):
        return None
    return text


def assess(
    topics: Sequence[Topic], result: SessionResult, language: str, reference_answers: Sequence[str]
) -> tuple[tuple[TopicScore, ...], ReportDetails]:
    """Build the whole report except the texts of a model. Raises InconsistentResultError when the parts differ."""
    result.verify()
    if unknown := {item.topic_id for item in result.evidence} - {topic.id for topic in topics}:
        raise InconsistentResultError(result.session_id, f"Evidence of unknown topics {sorted(unknown)}")
    scores, details = [], []
    for topic in topics:
        evidence = [item for item in result.evidence if item.topic_id == topic.id]
        reported = result.covered.get(topic.id, ())
        covered = tuple(item for item in topic.must_cover if item in reported)
        scores.append(TopicScore(topic.id, topic.title, topic.required, topic.weight, compute_verdict(topic, evidence)))
        details.append(
            TopicDetails(
                topic_id=topic.id,
                covered=covered,
                missed=tuple(item for item in topic.must_cover if item not in covered),
                evidence=tuple(_to_topic_evidence(item, result, reference_answers) for item in evidence),
            )
        )
    summary = _summarize(scores, details, language)
    return tuple(scores), ReportDetails(summary=summary, topics=tuple(details))


def _to_topic_evidence(item: Evidence, result: SessionResult, reference_answers: Sequence[str]) -> TopicEvidence:
    quotes = tuple(quote.text for quote in item.quotes if not result.messages[quote.message_seq].is_skipped)
    return TopicEvidence(
        answer_seq=item.answer_seq,
        level=item.level,
        quotes=quotes,
        reasoning="" if has_reference_answer(item.reasoning, reference_answers, quotes) else item.reasoning,
        is_assisted=item.is_assisted,
        is_skipped=result.messages[item.answer_seq].is_skipped,
    )


def _summarize(scores: Sequence[TopicScore], details: Sequence[TopicDetails], language: str) -> str:
    strengths, growth = [], []
    for score, topic in zip(scores, details, strict=True):
        if score.verdict in (Verdict.STRONG, Verdict.ADEQUATE):
            strengths.append(score.title)
        elif score.verdict == Verdict.WEAK:
            missed = ", ".join(topic.missed[:3])
            growth.append(f"{score.title} ({missed})" if missed else score.title)
    strengths_line, growth_line = SUMMARIES.get(language[:2], SUMMARIES["en"])
    lines = []
    if strengths:
        lines.append(strengths_line.format(strengths=", ".join(strengths)))
    if growth:
        lines.append(growth_line.format(growth=", ".join(growth)))
    return "\n".join(lines)


def _without_link(text: str) -> str | None:
    return None if has_link(text) else text


def _has_invented_quote(text: str, quotes: Iterable[str]) -> bool:
    """A short phrase in quotation marks can be a term, but a longer one reads as the words of the person."""
    known = [_normalize(quote) for quote in quotes]
    return any(not any(phrase in quote for quote in known) for phrase in _find_quotations(text))


def _find_quotations(text: str) -> list[str]:
    phrases = [_normalize(next(group for group in groups if group)) for groups in QUOTATION.findall(text)]
    return [phrase for phrase in phrases if len(phrase.split()) >= PHRASE_WORDS]


def _normalize(text: str) -> str:
    """Case, spaces and the punctuation at the end may differ when a sentence quotes a part of an answer."""
    return " ".join(text.casefold().split()).strip(".,;:!?…")
