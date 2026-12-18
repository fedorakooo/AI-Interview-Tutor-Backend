from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError
from shared_models.assessment import AssessmentTemplateSnapshot, CvPolicy
from shared_models.assessment.mocks import mock_template
from shared_models.interview import TRAINING_DURATIONS, InterviewContext, TrainingTemplateSnapshot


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
    assert not {"red_flags", "attempt_limit"} & TrainingTemplateSnapshot.model_fields.keys()


@pytest.mark.parametrize("minutes", [15, 30, 45, 60])
def test_allowed_durations(minutes: int) -> None:
    assert TrainingTemplateSnapshot.model_validate(payload(duration_minutes=minutes)).duration_minutes == minutes
    assert minutes in TRAINING_DURATIONS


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


def test_stored_hiring_template_keeps_its_own_durations() -> None:
    stored = mock_template().model_dump(mode="json") | {"duration_minutes": 90}

    assert AssessmentTemplateSnapshot.model_validate(stored).duration_minutes == 90


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        (payload(), TrainingTemplateSnapshot),
        (mock_template(CvPolicy.OPTIONAL).model_dump(mode="json"), AssessmentTemplateSnapshot),
    ],
)
def test_context_never_reads_one_template_as_the_other(template: dict[str, Any], expected: type) -> None:
    context = InterviewContext.model_validate(
        {
            "session_id": str(UUID(int=1)),
            "workspace_id": str(UUID(int=2)),
            "template": template,
            "template_version": 1,
            "level": "middle",
            "cv_policy": "optional",
            "language": "ru",
            "start_deadline": "2026-12-16T10:30:00Z",
        }
    )

    assert type(context.template) is expected
    assert InterviewContext.model_validate_json(context.model_dump_json()) == context
