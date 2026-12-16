from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from shared_models.cv.cv_data import CVData
from shared_models.cv.cv_items import SkillItem
from shared_models.messaging.cv_analysis import (
    CVAnalysisJobMessage,
)


class TestCVAnalysisJobMessage:
    def test_accepts_legacy_url_field(self) -> None:
        message = CVAnalysisJobMessage.model_validate(
            {
                "user_id": str(uuid4()),
                "url": "cvs/user/resume.pdf",
                "published_at": "2026-07-03T10:00:00+00:00",
            }
        )

        assert message.s3_object_key == "cvs/user/resume.pdf"
        assert message.correlation_id is not None

    def test_rejects_missing_s3_object_key(self) -> None:
        with pytest.raises(ValidationError):
            CVAnalysisJobMessage.model_validate(
                {
                    "correlation_id": str(uuid4()),
                    "user_id": str(uuid4()),
                    "published_at": datetime.now(UTC).isoformat(),
                }
            )

    def test_json_round_trip(self) -> None:
        original = CVAnalysisJobMessage(
            correlation_id=uuid4(),
            user_id=uuid4(),
            s3_object_key="cvs/user/resume.pdf",
            original_filename="resume.pdf",
            published_at=datetime.now(UTC),
        )
        restored = CVAnalysisJobMessage.model_validate_json(original.model_dump_json())
        assert restored == original


class TestCVData:
    def test_rejects_string_skills(self) -> None:
        with pytest.raises(ValidationError):
            CVData.model_validate({"user_name": "Jane Doe", "skills": ["Python", "FastAPI"]})

    def test_accepts_structured_skills(self) -> None:
        cv_data = CVData.model_validate(
            {
                "user_name": "Jane Doe",
                "skills": [
                    {"name": "LangChain", "category": "tool"},
                    {"name": "FastAPI", "category": "framework"},
                ],
            }
        )

        assert cv_data.skills == [
            SkillItem(name="LangChain", category="tool"),
            SkillItem(name="FastAPI", category="framework"),
        ]
