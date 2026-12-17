"""Journals with the verdicts of the old rules. Interview Runtime writes and checks the same file."""

import json
from pathlib import Path
from typing import Any

from shared_models.assessment import AssessmentTemplateSnapshot, SessionResultView

from platform_core.assessment.adapters.interview_results import _to_result
from platform_core.assessment.domain.scoring import Topic
from platform_core.assessment.domain.session_result import SessionResult

PATH = Path(__file__).resolve().parents[5] / "libs/contracts/tests/session_results/verdicts.json"
SAMPLES: dict[str, Any] = json.loads(PATH.read_text(encoding="utf-8"))
TEMPLATE = AssessmentTemplateSnapshot.model_validate(SAMPLES["template"])
REFERENCE_ANSWERS = [item.reference_answer for item in TEMPLATE.custom_questions if item.reference_answer]
TOPICS = [
    Topic(
        id=item.id,
        title=item.skill,
        required=item.required,
        weight=item.weight,
        min_evidence=item.min_evidence,
        must_cover=tuple(item.must_cover),
        strong_signals=tuple(item.strong_signals),
        weak_signals=tuple(item.weak_signals),
    )
    for item in TEMPLATE.criteria
]


def sample_result(changes: list[dict[str, Any]] | None = None) -> SessionResult:
    """The whole journal. ``changes`` replace the fields of its evidence one by one."""
    evidence = SAMPLES["result"]["evidence"]
    changes = changes or [{} for _ in evidence]
    changed = [{**item, **change} for item, change in zip(evidence, changes, strict=True)]
    return _to_result(SessionResultView.model_validate({**SAMPLES["result"], "evidence": changed}))
