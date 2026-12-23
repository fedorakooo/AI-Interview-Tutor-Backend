"""The level of a skill. It is computed from the evidence every time and never stored, so nobody can correct it.

A change of a number here changes every profile at once. No model takes part.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import groupby
from typing import Final
from uuid import UUID

from shared_models.interview import InterviewLevel

from platform_core.knowledge.dictionary import SkillDictionary

# An older result counts half as much as one that came this much later. A skill without a newer check is outdated.
HALF_LIFE: Final = timedelta(days=90)
FRESH_FOR: Final = timedelta(days=90)
ASSISTED_WEIGHT: Final = 0.5
STRONG_FROM: Final = 75
ADEQUATE_FROM: Final = 40
# One independent answer is enough for the highest level, and one answer after a hint is not.
STRONG_SUPPORT: Final = 0.75


class Result(StrEnum):
    STRONG = "strong"
    ADEQUATE = "adequate"
    WEAK = "weak"
    NOT_ASSESSED = "not_assessed"


RESULT_POINTS: Final = {Result.STRONG: 100, Result.ADEQUATE: 50, Result.WEAK: 0}


class EvidenceSource(StrEnum):
    SYSTEM_TEMPLATE = "system_template"
    ORGANIZATION_TEMPLATE = "organization_template"
    # A model wrote the topics for this one interview and nobody checked them.
    GENERATED = "generated"


SOURCE_WEIGHTS: Final = {
    EvidenceSource.SYSTEM_TEMPLATE: 1.0,
    EvidenceSource.ORGANIZATION_TEMPLATE: 1.0,
    EvidenceSource.GENERATED: 0.8,
}


class Change(StrEnum):
    IMPROVED = "improved"
    DECLINED = "declined"
    UNCHANGED = "unchanged"


class Gap(StrEnum):
    WEAK = "weak"
    OUTDATED = "outdated"
    NOT_ASSESSED = "not_assessed"


@dataclass(frozen=True, kw_only=True)
class SkillEvidence:
    """What one interview says about one topic. ``algorithm_version`` tells which rules gave the ``result``."""

    session_id: UUID
    topic_id: str
    skill_key: str
    title: str
    result: Result
    is_assisted: bool
    source: EvidenceSource
    interview_level: InterviewLevel
    checked_at: datetime
    algorithm_version: str

    @property
    def weight(self) -> float:
        return SOURCE_WEIGHTS[self.source] * (ASSISTED_WEIGHT if self.is_assisted else 1.0)


@dataclass(frozen=True, kw_only=True)
class Skill:
    """``level`` and ``score`` are empty while no interview has given a verdict. ``evidence`` starts with the oldest."""

    key: str
    name: str
    level: Result
    score: int | None
    change: Change | None
    checked_at: datetime | None
    is_outdated: bool
    evidence: tuple[SkillEvidence, ...]

    @property
    def gap(self) -> Gap | None:
        if self.level == Result.NOT_ASSESSED:
            return Gap.NOT_ASSESSED
        if self.level == Result.WEAK:
            return Gap.WEAK
        return Gap.OUTDATED if self.is_outdated else None


def build_profile(evidence: Iterable[SkillEvidence], dictionary: SkillDictionary, now: datetime) -> list[Skill]:
    """The order of ``evidence`` has no effect. The skills of the latest interview come first."""
    found: dict[str, list[SkillEvidence]] = defaultdict(list)
    for item in evidence:
        # The dictionary may have learned a synonym after the evidence was stored.
        found[dictionary.resolve(item.skill_key)].append(item)
    skills = [_build_skill(key, items, dictionary, now) for key, items in sorted(found.items())]
    return sorted(skills, key=lambda skill: skill.evidence[-1].checked_at, reverse=True)


def _build_skill(key: str, items: list[SkillEvidence], dictionary: SkillDictionary, now: datetime) -> Skill:
    items = sorted(items, key=lambda item: (item.checked_at, item.session_id, item.topic_id))
    assessed = [item for item in items if item.result != Result.NOT_ASSESSED]
    checked_at = assessed[-1].checked_at if assessed else None
    score, level = _rate(assessed)
    return Skill(
        key=key,
        name=dictionary.get_name(key) or items[-1].title,
        level=level,
        score=score,
        change=_compare(assessed),
        checked_at=checked_at,
        is_outdated=checked_at is not None and now - checked_at > FRESH_FOR,
        evidence=tuple(items),
    )


def _rate(assessed: Sequence[SkillEvidence]) -> tuple[int | None, Result]:
    """The age is counted from the latest result, so time alone makes a skill outdated and never changes its score."""
    if not assessed:
        return None, Result.NOT_ASSESSED
    latest = assessed[-1].checked_at
    weights = [item.weight * 0.5 ** ((latest - item.checked_at) / HALF_LIFE) for item in assessed]
    points = sum(RESULT_POINTS[item.result] * weight for item, weight in zip(assessed, weights, strict=True))
    score = int(points / sum(weights) + 0.5)
    if score >= STRONG_FROM and sum(weights) >= STRONG_SUPPORT:
        return score, Result.STRONG
    return score, Result.ADEQUATE if score >= ADEQUATE_FROM else Result.WEAK


def _compare(assessed: Sequence[SkillEvidence]) -> Change | None:
    """Compare the two latest interviews. Two topics of one interview can be the same skill, so they count together."""
    points = [
        sum(values) / len(values)
        for _, group in groupby(assessed, key=lambda item: item.session_id)
        for values in [[RESULT_POINTS[item.result] for item in group]]
    ]
    if len(points) < 2:
        return None
    if points[-1] == points[-2]:
        return Change.UNCHANGED
    return Change.IMPROVED if points[-1] > points[-2] else Change.DECLINED
