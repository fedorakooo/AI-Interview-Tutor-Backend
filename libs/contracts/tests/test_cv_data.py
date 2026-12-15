from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from pydantic import BaseModel, ValidationError
from shared_models.cv import (
    AchievementItem,
    CVData,
    EducationItem,
    ExperienceItem,
    LanguageItem,
    PetProjectItem,
    SkillItem,
)
from shared_models.messaging.cv_analysis import CVAnalysisDocument


def test_detailed_cv_survives_json_and_mongo_serialization() -> None:
    payload = {
        "user_name": "Анна Иванова",
        "experience": [
            {
                "company": "Example Company",
                "role": "Backend Developer",
                "start_date": "2024-06",
                "end_date": "Present",
                "responsibilities": ["Разрабатывала REST API."],
                "achievements": [
                    {
                        "description": "Оптимизировала выполнение отчёта.",
                        "metric_as_stated": "Время выполнения сократилось с 20 до 5 секунд.",
                    }
                ],
                "technologies": ["Python", "FastAPI"],
            }
        ],
        "skills": [{"name": "Python", "category": "programming_language"}],
    }
    cv = CVData.model_validate(payload)
    assert CVData.model_validate_json(cv.model_dump_json()) == cv

    document = CVAnalysisDocument(
        correlation_id=uuid4(),
        user_id=uuid4(),
        s3_object_key="cvs/synthetic/resume.pdf",
        published_at=datetime.now(UTC),
        analyzed_at=datetime.now(UTC),
        cv=cv,
    ).to_mongo_dict()

    assert "cv" not in document
    assert document["experience"] == payload["experience"]
    assert document["user_name"] == payload["user_name"]
    cv_payload = {field: document[field] for field in CVData.model_fields}
    assert CVData.model_validate(cv_payload) == cv


@pytest.mark.parametrize("value", [None, "", " \t\n", "  Анна Иванова  "])
@pytest.mark.parametrize("model, field", [(CVData, "user_name"), (ExperienceItem, "company")])
def test_identity_strings_are_trimmed_and_blanks_become_none(
    model: type[BaseModel], field: str, value: str | None
) -> None:
    result = model.model_validate({field: value})
    assert getattr(result, field) == (value.strip() or None if value is not None else None)


@pytest.mark.parametrize("model, field", [(CVData, "user_name"), (ExperienceItem, "company")])
def test_missing_identity_is_unknown(model: type[BaseModel], field: str) -> None:
    assert getattr(model.model_validate({}), field) is None


@pytest.mark.parametrize("value", [False, 0, {}, "x" * 257])
@pytest.mark.parametrize("model, field", [(CVData, "user_name"), (ExperienceItem, "company")])
def test_invalid_identity_is_not_replaced_with_unknown(model: type[BaseModel], field: str, value: Any) -> None:
    with pytest.raises(ValidationError) as exc_info:
        model.model_validate({field: value})
    assert exc_info.value.errors()[0]["loc"] == (field,)


def test_incomplete_cv_keeps_known_experience_without_inventing_achievements() -> None:
    cv = CVData.model_validate(
        {
            "experience": [
                {
                    "role": "Backend Developer",
                    "responsibilities": ["Разрабатывал API."],
                    "technologies": ["Python"],
                }
            ]
        }
    )
    assert cv.user_name is None
    experience = cv.experience[0]
    assert experience.company is None
    assert experience.responsibilities == ["Разрабатывал API."]
    assert experience.technologies == ["Python"]
    assert experience.achievements == []


def test_qualitative_achievement_does_not_require_a_metric() -> None:
    achievement = AchievementItem(description="  Автоматизировал ручную обработку отчётов.  ")
    assert achievement.description == "Автоматизировал ручную обработку отчётов."
    assert achievement.metric_as_stated is None


@pytest.mark.parametrize("field", ["responsibilities", "achievements", "technologies"])
def test_missing_null_and_empty_experience_lists_have_the_same_result(field: str) -> None:
    assert getattr(ExperienceItem(), field) == []
    assert getattr(ExperienceItem.model_validate({field: None}), field) == []
    assert getattr(ExperienceItem.model_validate({field: []}), field) == []


@pytest.mark.parametrize("field", ["responsibilities", "achievements", "technologies"])
@pytest.mark.parametrize("value", [False, 0, "", {}, "Python"])
def test_wrong_list_types_are_errors_including_falsy_values(field: str, value: Any) -> None:
    with pytest.raises(ValidationError) as exc_info:
        ExperienceItem.model_validate({field: value})
    assert exc_info.value.errors()[0]["loc"] == (field,)
    assert exc_info.value.errors()[0]["type"] == "list_type"


@pytest.mark.parametrize("field", ["responsibilities", "technologies"])
@pytest.mark.parametrize("value", ["", " \t\n", None, 42])
def test_invalid_text_items_are_not_dropped(field: str, value: Any) -> None:
    with pytest.raises(ValidationError) as exc_info:
        ExperienceItem.model_validate({field: [value]})
    assert exc_info.value.errors()[0]["loc"] == (field, 0)


def test_experience_text_items_are_trimmed() -> None:
    experience = ExperienceItem(
        responsibilities=["  Разрабатывал API.\n"],
        technologies=[" Python ", "\tFastAPI"],
    )
    assert experience.responsibilities == ["Разрабатывал API."]
    assert experience.technologies == ["Python", "FastAPI"]


@pytest.mark.parametrize(
    "achievement, location",
    [
        ({}, ("description",)),
        ({"description": " \t"}, ("description",)),
        ({"description": None}, ("description",)),
        ({"description": "Ускорил отчёт.", "metric_as_stated": 4}, ("metric_as_stated",)),
        ("Ускорил отчёт.", ()),
    ],
)
def test_invalid_achievement_reports_its_nested_location(achievement: Any, location: tuple[str, ...]) -> None:
    with pytest.raises(ValidationError) as exc_info:
        CVData.model_validate({"experience": [{"achievements": [achievement]}]})
    assert exc_info.value.errors()[0]["loc"] == ("experience", 0, "achievements", 0, *location)


@pytest.mark.parametrize(
    "model, payload",
    [
        (CVData, {}),
        (EducationItem, {}),
        (ExperienceItem, {}),
        (AchievementItem, {"description": "Автоматизировал отчёт."}),
        (LanguageItem, {"language": "English"}),
        (PetProjectItem, {}),
        (SkillItem, {"name": "Python"}),
    ],
)
def test_unknown_fields_are_rejected_by_all_cv_models(model: type[BaseModel], payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as exc_info:
        model.model_validate({**payload, "unexpected": "synthetic value"})
    assert exc_info.value.errors()[0]["loc"] == ("unexpected",)
    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


def test_misspelled_achievement_field_is_not_silently_lost() -> None:
    with pytest.raises(ValidationError) as exc_info:
        CVData.model_validate({"experience": [{"achievement": [{"description": "Ускорил отчёт."}]}]})
    assert exc_info.value.errors()[0]["loc"] == ("experience", 0, "achievement")
    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


def test_long_professional_text_is_preserved_without_truncation() -> None:
    text = "Подробное описание профессионального результата. " * 150
    experience = ExperienceItem(
        responsibilities=[text],
        achievements=[AchievementItem(description=text, metric_as_stated="с 20 до 5 секунд")],
    )
    restored = ExperienceItem.model_validate_json(experience.model_dump_json())
    assert restored.responsibilities == [text.strip()]
    assert restored.achievements[0].description == text.strip()
    assert restored.achievements[0].metric_as_stated == "с 20 до 5 секунд"


def test_json_schema_exposes_the_fixed_contract_for_structured_output() -> None:
    schema = CVData.model_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["user_name"]["default"] is None
    experience_schema = schema["$defs"]["ExperienceItem"]
    assert experience_schema["additionalProperties"] is False
    assert {"responsibilities", "achievements", "technologies"} <= experience_schema["properties"].keys()
    achievement_schema = schema["$defs"]["AchievementItem"]
    assert achievement_schema["additionalProperties"] is False
    assert achievement_schema["required"] == ["description"]
    assert achievement_schema["properties"]["description"]["minLength"] == 1
