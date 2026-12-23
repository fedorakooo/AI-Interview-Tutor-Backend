from typing import Any

import pytest
from pydantic import ValidationError
from shared_models.assessment import CvPolicy
from shared_models.interview import TrainingTemplateSnapshot


def topic(**changes: Any) -> dict[str, Any]:
    return {"id": "sql", "skill": "SQL", "required": True, "weight": 60} | changes


def payload(**changes: Any) -> dict[str, Any]:
    return {
        "level": "middle",
        "language": "ru",
        "duration_minutes": 30,
        "mode": "technical",
        "question_count": 8,
        "topics": [topic(), topic(id="http", skill="HTTP", required=False, weight=40)],
        "custom_questions": [{"focus_id": "sql", "text": "Что такое индекс?"}],
    } | changes


def test_template_round_trips_through_json() -> None:
    template = TrainingTemplateSnapshot.model_validate(payload())

    assert TrainingTemplateSnapshot.model_validate_json(template.model_dump_json()) == template
    assert (template.schema_version, template.cv_policy) == (3, CvPolicy.OPTIONAL)


@pytest.mark.parametrize("minutes", [15, 30, 45, 60])
def test_allowed_durations(minutes: int) -> None:
    assert TrainingTemplateSnapshot.model_validate(payload(duration_minutes=minutes)).duration_minutes == minutes


@pytest.mark.parametrize(
    "changes",
    [
        {"duration_minutes": 20},
        {"duration_minutes": 90},
        {"level": "principal"},
        {"level": None},
        {"language": "de"},
        {"language": "en-US"},
        {"topics": []},
        {"topics": [topic(weight=99)]},
        {"topics": [topic(weight=100, required=False)], "custom_questions": []},
        {"topics": [topic(weight=50), topic(weight=50)]},
        {"topics": [topic(weight=100, skill="  ")]},
        {"topics": [topic(weight=100, min_evidence=4, max_questions=2)]},
        {"custom_questions": [{"focus_id": "missing", "text": "?"}]},
    ],
)
def test_wrong_template_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TrainingTemplateSnapshot.model_validate(payload(**changes))
