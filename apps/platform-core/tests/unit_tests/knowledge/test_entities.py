from datetime import UTC, datetime, timedelta
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import pytest
from shared_models.interview import InterviewLevel

from platform_core.knowledge.dictionary import SkillDictionary, SkillEntry
from platform_core.knowledge.entities import EvidenceSource, Gap, Result, Skill, SkillEvidence, build_profile

NOW = datetime(2026, 12, 23, tzinfo=UTC)
STRONG, ADEQUATE, WEAK, NOT_ASSESSED = Result.STRONG, Result.ADEQUATE, Result.WEAK, Result.NOT_ASSESSED


def proof(result: Result = STRONG, *, days_ago: float = 0, **changes: Any) -> SkillEvidence:
    values: dict[str, Any] = {
        "session_id": uuid4(),
        "topic_id": "sql",
        "skill_key": "sql",
        "title": "SQL",
        "result": result,
        "is_assisted": False,
        "source": EvidenceSource.SYSTEM_TEMPLATE,
        "interview_level": InterviewLevel.MIDDLE,
        "checked_at": NOW - timedelta(days=days_ago),
        "algorithm_version": "scoring-1",
    }
    return SkillEvidence(**{**values, **changes})


def rate(*evidence: SkillEvidence, now: datetime = NOW) -> Skill:
    [skill] = build_profile(evidence, SkillDictionary(), now)
    return skill


@pytest.mark.parametrize(("result", "score"), [(STRONG, 100), (ADEQUATE, 50), (WEAK, 0), (NOT_ASSESSED, None)])
def test_one_independent_result_gives_its_own_level(result: Result, score: int | None) -> None:
    skill = rate(proof(result))
    assert (skill.level, skill.score, skill.change) == (result, score, None)


def test_answer_with_a_hint_weighs_less() -> None:
    weak = proof(WEAK)
    independent, assisted = rate(weak, proof(STRONG)), rate(weak, proof(STRONG, is_assisted=True))
    assert (independent.score, assisted.score) == (50, 33)
    assert rate(proof(STRONG, is_assisted=True)).level == ADEQUATE


def test_unchecked_topics_of_a_model_weigh_less() -> None:
    generated = proof(STRONG, source=EvidenceSource.GENERATED)
    assert rate(generated).level == STRONG
    assert rate(proof(WEAK), generated).score == 44


def test_newer_result_weighs_more() -> None:
    assert rate(proof(WEAK, days_ago=90), proof(STRONG)).score == 67
    assert rate(proof(STRONG, days_ago=90), proof(WEAK)).score == 33


def test_time_makes_a_skill_outdated_and_keeps_its_score() -> None:
    evidence = [proof(WEAK, days_ago=30), proof(STRONG)]
    now, later = rate(*evidence), rate(*evidence, now=NOW + timedelta(days=91))
    assert (now.score, now.level) == (later.score, later.level)
    assert (now.gap, later.gap) == (None, Gap.OUTDATED)
    assert not rate(*evidence, now=NOW + timedelta(days=90)).is_outdated


def test_topic_without_a_verdict_changes_nothing() -> None:
    before, after = rate(proof(STRONG, days_ago=5)), rate(proof(STRONG, days_ago=5), proof(NOT_ASSESSED))
    assert (before.score, before.level, before.checked_at) == (after.score, after.level, after.checked_at)
    assert rate(proof(NOT_ASSESSED)).gap == Gap.NOT_ASSESSED


def test_order_of_the_evidence_has_no_effect() -> None:
    evidence = [
        proof(WEAK, days_ago=70, is_assisted=True),
        proof(ADEQUATE, days_ago=33),
        proof(STRONG, days_ago=33, source=EvidenceSource.GENERATED),
        proof(STRONG, skill_key="python.testing", title="Python: Testing"),
    ]
    profiles = [build_profile(items, SkillDictionary(), NOW) for items in permutations(evidence)]
    assert all(profile == profiles[0] for profile in profiles)


def test_change_compares_the_two_latest_interviews() -> None:
    session_id = UUID(int=1)
    pair = [
        proof(STRONG, session_id=session_id, topic_id="postgres"),
        proof(WEAK, session_id=session_id, topic_id="postgresql"),
    ]
    assert rate(*pair).change is None
    assert rate(proof(WEAK, days_ago=1), *pair).change == "improved"
    assert rate(proof(STRONG, days_ago=1), *pair).change == "declined"
    assert rate(proof(ADEQUATE, days_ago=1), *pair).change == "unchanged"


def test_new_synonym_joins_the_evidence_that_is_already_stored() -> None:
    evidence = [proof(skill_key="postgres", title="Postgres"), proof(skill_key="postgresql", title="PostgreSQL")]
    assert len(build_profile(evidence, SkillDictionary(), NOW)) == 2
    dictionary = SkillDictionary([SkillEntry(name="PostgreSQL", synonyms=["Postgres"])])
    [skill] = build_profile(evidence, dictionary, NOW)
    assert (skill.key, skill.name, len(skill.evidence)) == ("postgresql", "PostgreSQL", 2)
