"""Journals with the verdicts of this service. Platform Core must give the same ones.

TEMP(step-5.12): the file goes away together with the report rules of this service. To write it again, run
``python -m tests.fakes.verdict_samples`` in this folder.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from typing import Any

from shared_models.assessment import mocks
from src.application.mappers.session_result_mapper import SessionResultMapper
from src.domain.entities.session_state import SessionState
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.services.assessment_builder import AssessmentBuilder
from src.domain.services.journal_folder import JournalFolder
from src.domain.value_objects.focus_area import FocusArea

from tests.fakes.builders import build_events, build_template

PATH = Path(__file__).resolve().parents[4] / "libs/contracts/tests/session_results/verdicts.json"
GENERATED_AT = datetime(2026, 11, 3, tzinfo=UTC)
LEVEL_PAIRS = list(product(EvidenceLevel, repeat=2))


def build_samples() -> dict[str, Any]:
    """One whole journal, and variants of it that change only the levels and the signals of its evidence."""
    state = JournalFolder.fold(build_events())
    return {
        "template": mocks.mock_template().model_dump(mode="json"),
        "result": SessionResultMapper.to_view(state).model_dump(mode="json"),
        "cases": [_case(state)] + [_case(_variant(state, shift)) for shift in range(3 * len(LEVEL_PAIRS))],
    }


def _variant(state: SessionState, shift: int) -> SessionState:
    """Give every topic other levels, and go through no signals, weak ones and both kinds of signals."""
    template = build_template()
    evidence = list(state.evidence)
    for position, focus in enumerate(template.criteria):
        levels = LEVEL_PAIRS[(shift + position) % len(LEVEL_PAIRS)]
        signals = _signals(focus, (shift // len(LEVEL_PAIRS) + position) % 3)
        own = [index for index, item in enumerate(evidence) if item.focus_id == focus.id]
        for index, level in zip(own, levels, strict=False):
            evidence[index] = replace(evidence[index], level=EvidenceLevel(level), matched_signals=signals)
    return replace(state, evidence=evidence)


def _signals(focus: FocusArea, kind: int) -> tuple[str, ...]:
    return ((), focus.weak_signals[:1], focus.strong_signals + focus.weak_signals[:1])[kind]


def _case(state: SessionState) -> dict[str, Any]:
    assessment = AssessmentBuilder.build(build_template(CvPolicy.REQUIRED), state, None, "comparison", GENERATED_AT)
    return {
        "evidence": [
            {"level": item.level.value, "matched_signals": list(item.matched_signals)} for item in state.evidence
        ],
        "topics": {
            item.focus_id: {
                "verdict": item.verdict.value,
                "confidence": item.confidence,
                "covered": list(item.covered_must_cover),
                "missed": list(item.missed_must_cover),
            }
            for item in assessment.focus
        },
    }


if __name__ == "__main__":
    PATH.write_text(json.dumps(build_samples(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
