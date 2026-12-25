from uuid import uuid4

import pytest
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.services.evidence_builder import EvidenceBuilder
from src.domain.value_objects.evidence_draft import EvidenceDraft
from src.domain.value_objects.evidence_item import EvidenceItem

from tests.fakes.builders import build_template
from tests.fakes.template import INDEX_SIGNAL, ORM_SIGNAL

ANSWER = "I read the plan and trust the ORM"


def build(level: EvidenceLevel, asked_focus_id: str) -> list[EvidenceItem]:
    draft = EvidenceDraft(
        focus_id="databases",
        level=level,
        quotes=("read the plan",),
        reasoning="A remark.",
        matched_signals=(INDEX_SIGNAL, ORM_SIGNAL),
    )
    return EvidenceBuilder.build((draft,), build_template(CvPolicy.REQUIRED), asked_focus_id, uuid4(), 1, 2, ANSWER)


def test_weak_remark_about_another_topic_is_no_evidence() -> None:
    assert build(EvidenceLevel.WEAK, "python_core") == []
    assert [item.level for item in build(EvidenceLevel.WEAK, "databases")] == [EvidenceLevel.WEAK]


@pytest.mark.parametrize("level", [EvidenceLevel.ADEQUATE, EvidenceLevel.STRONG])
def test_good_remark_about_another_topic_counts_without_its_weak_signals(level: EvidenceLevel) -> None:
    [side] = build(level, "python_core")
    [own] = build(level, "databases")

    assert (side.level, side.matched_signals) == (level, (INDEX_SIGNAL,))
    assert own.matched_signals == (INDEX_SIGNAL, ORM_SIGNAL)
