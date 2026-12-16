from uuid import UUID

import pytest
from pydantic import ValidationError
from shared_models.cv import CvAnalysisView, CVData
from shared_models.messaging import (
    AnalysisStatus,
    CvAnalysisCompleted,
    CvAnalysisCompletedPayload,
    CvAnalysisFailed,
    EventEnvelope,
    ExtractionMetadata,
)

CV_ID = UUID(int=1)
METADATA = ExtractionMetadata(method="docling", page_count=1, char_count=10, duration_ms=5)


def completed() -> CvAnalysisCompleted:
    payload = CvAnalysisCompletedPayload(
        correlation_id=CV_ID, cv=CVData(user_name="Robin Secret"), extraction_metadata=METADATA
    )
    return CvAnalysisCompleted(correlation_id=CV_ID, payload=payload)


def test_events_keep_the_common_envelope() -> None:
    event = completed()
    body = event.model_dump_json()
    assert CvAnalysisCompleted.model_validate_json(body) == event
    assert EventEnvelope[CvAnalysisCompletedPayload].model_validate_json(body).payload == event.payload


def test_an_event_of_another_type_is_refused() -> None:
    with pytest.raises(ValidationError):
        CvAnalysisFailed.model_validate_json(completed().model_dump_json())


def test_personal_data_stays_out_of_repr_and_validation_errors() -> None:
    assert "Secret" not in repr(completed())
    body = completed().model_dump(mode="json")
    body["payload"]["cv"]["skills"] = "Secret"
    with pytest.raises(ValidationError) as error:
        CvAnalysisCompletedPayload.model_validate(body["payload"])
    assert "Secret" not in str(error.value)


def test_the_view_hides_the_cv_in_repr() -> None:
    view = CvAnalysisView(
        correlation_id=CV_ID, status=AnalysisStatus.COMPLETED, cv=CVData(specialization="Secret specialization")
    )
    assert "Secret" not in repr(view)
