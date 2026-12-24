"""Which skills an adaptive interview is about. The rule is deterministic, and no model takes part in the choice."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

from platform_core.knowledge.entities import Gap, Result, Skill
from platform_core.training.public import clean_topic_name

MAX_TOPICS: Final = 5
# With less than this the person takes a usual training first.
MIN_INTERVIEWS: Final = 2
MIN_CHECKED_SKILLS: Final = 3

PRIORITY: Final = (Gap.WEAK, Gap.OUTDATED, Gap.NOT_ASSESSED)


class Refusal(StrEnum):
    NOT_ENOUGH_DATA = "not_enough_data"
    NO_GAPS = "no_gaps"


@dataclass(frozen=True)
class Proposal:
    """``refusal`` is set exactly when there are no ``skills``. The first skill is the most important one."""

    skills: tuple[Skill, ...] = ()
    refusal: Refusal | None = None


def propose_skills(profile: Sequence[Skill], names: Mapping[str, str] | None = None) -> Proposal:
    """The weak skills come first, then the outdated and then the unchecked ones. A skill without a gap never comes.

    ``names`` are the names in the language of the interview by the key of the skill, for the skills that have one.
    """
    results = [item for skill in profile for item in skill.evidence if item.result != Result.NOT_ASSESSED]
    checked = [skill for skill in profile if skill.level != Result.NOT_ASSESSED]
    if len({item.session_id for item in results}) < MIN_INTERVIEWS or len(checked) < MIN_CHECKED_SKILLS:
        return Proposal(refusal=Refusal.NOT_ENOUGH_DATA)
    gaps = sorted((skill for skill in profile if skill.gap is not None), key=_order)
    chosen = _keep_nameable(gaps, names or {})[:MAX_TOPICS]
    return Proposal(tuple(chosen)) if chosen else Proposal(refusal=Refusal.NO_GAPS)


def _keep_nameable(skills: Iterable[Skill], names: Mapping[str, str]) -> list[Skill]:
    """Training leaves out a topic with a refused name and a second topic with the same one, so they are not offered."""
    found: dict[str, Skill] = {}
    for skill in skills:
        if name := clean_topic_name(names.get(skill.key, skill.name)).casefold():
            found.setdefault(name, skill)
    return list(found.values())


def _order(skill: Skill) -> tuple[int, float, datetime, str]:
    """In one group the lowest score goes first, and of the outdated skills the oldest check. The key breaks a tie."""
    assert skill.gap is not None
    last_seen = skill.checked_at or skill.evidence[-1].checked_at
    score = 0 if skill.gap == Gap.OUTDATED else skill.score or 0
    return PRIORITY.index(skill.gap), score, last_seen.astimezone(UTC), skill.key
