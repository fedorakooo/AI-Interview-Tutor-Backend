from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError
from shared_models.assessment.contracts import CvPolicy
from shared_models.assessment.mocks import mock_template
from shared_models.interview import InterviewContext


def payload(policy: CvPolicy = CvPolicy.REQUIRED, **changes: Any) -> dict[str, Any]:
    cv = None if policy == CvPolicy.NONE else {"specialization": "Backend", "skills": ["Python"]}
    return {
        "schema_version": 3,
        "session_id": str(UUID(int=1)),
        "workspace_id": str(UUID(int=2)),
        "template": mock_template(policy).model_dump(mode="json"),
        "template_version": 4,
        "level": "middle",
        "cv_policy": policy.value,
        "cv": cv,
        "language": "ru",
        "start_deadline": "2026-12-16T10:30:00Z",
        "locale": "ru-BY",
    } | changes


@pytest.mark.parametrize("policy", list(CvPolicy))
def test_context_round_trips_through_json(policy: CvPolicy) -> None:
    context = InterviewContext.model_validate(payload(policy))

    assert InterviewContext.model_validate_json(context.model_dump_json()) == context
    assert context.start_deadline == datetime(2026, 12, 16, 10, 30, tzinfo=UTC)


def test_level_and_locale_may_be_missing() -> None:
    context = InterviewContext.model_validate(payload(level=None, locale=None))

    assert (context.level, context.locale) == (None, None)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"level": "principal"},
        {"cv": None},
        {"cv_policy": "optional"},
        {"start_deadline": "2026-12-16T10:30:00"},
    ],
)
def test_inconsistent_context_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        InterviewContext.model_validate(payload(**changes))


def test_cv_is_rejected_when_the_policy_excludes_it() -> None:
    with pytest.raises(ValidationError):
        InterviewContext.model_validate(payload(CvPolicy.NONE, cv={"skills": ["Python"]}))


@pytest.mark.parametrize("field", ["user_name", "name", "email", "phone", "contacts"])
def test_cv_snapshot_has_no_place_for_a_name_or_contacts(field: str) -> None:
    with pytest.raises(ValidationError) as error:
        InterviewContext.model_validate(payload(cv={"skills": ["Python"], field: "Alex Candidate"}))

    assert "Alex Candidate" not in str(error.value)
