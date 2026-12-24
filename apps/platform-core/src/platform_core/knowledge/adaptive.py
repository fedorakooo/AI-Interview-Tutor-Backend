"""Which skills an adaptive interview is about. The rule is deterministic, and no model takes part in the choice."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

from platform_core.knowledge.entities import Gap, Result, Skill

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


def propose_skills(profile: Sequence[Skill]) -> Proposal:
    """The weak skills come first, then the outdated and then the unchecked ones. A skill without a gap never comes."""
    results = [item for skill in profile for item in skill.evidence if item.result != Result.NOT_ASSESSED]
    checked = [skill for skill in profile if skill.level != Result.NOT_ASSESSED]
    if len({item.session_id for item in results}) < MIN_INTERVIEWS or len(checked) < MIN_CHECKED_SKILLS:
        return Proposal(refusal=Refusal.NOT_ENOUGH_DATA)
    chosen = sorted((skill for skill in profile if skill.gap is not None), key=_order)[:MAX_TOPICS]
    return Proposal(tuple(chosen)) if chosen else Proposal(refusal=Refusal.NO_GAPS)


def _order(skill: Skill) -> tuple[int, float, datetime, str]:
    """In one group the lowest score goes first, and of the outdated skills the oldest check. The key breaks a tie."""
    assert skill.gap is not None
    last_seen = skill.checked_at or skill.evidence[-1].checked_at
    score = 0 if skill.gap == Gap.OUTDATED else skill.score or 0
    return PRIORITY.index(skill.gap), score, last_seen.astimezone(UTC), skill.key
