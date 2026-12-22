from uuid import UUID

import pytest
from pydantic import ValidationError
from shared_models.assessment.report_texts import ReportTexts, ReportTopicText
from shared_models.assessment.views import SessionMessageView
from shared_models.messaging import ReportTextsCompleted, ReportTextsCompletedPayload, ReportTextsRequested

ASSESSMENT_ID = UUID(int=1)


def completed() -> ReportTextsCompleted:
    topic = ReportTopicText(topic_id="sql", explanation="Secret explanation", improvement="Secret improvement")
    payload = ReportTextsCompletedPayload(
        assessment_id=ASSESSMENT_ID,
        texts=ReportTexts(summary="Secret summary", topics=[topic]),
        prompt_version="report-texts-1",
        model="openai:gpt-4o-mini",
    )
    return ReportTextsCompleted(payload=payload)


def test_the_task_holds_only_the_id() -> None:
    assert ReportTextsRequested(assessment_id=ASSESSMENT_ID).model_dump(mode="json") == {
        "assessment_id": str(ASSESSMENT_ID)
    }


def test_the_result_round_trips_and_hides_the_texts() -> None:
    event = completed()

    assert ReportTextsCompleted.model_validate_json(event.model_dump_json()) == event
    assert "Secret" not in repr(event)
    body = event.model_dump(mode="json")
    body["payload"]["texts"]["topics"] = "Secret"
    with pytest.raises(ValidationError) as error:
        ReportTextsCompleted.model_validate(body)
    assert "Secret" not in str(error.value)


def test_an_empty_text_is_refused() -> None:
    with pytest.raises(ValidationError):
        ReportTopicText(topic_id="sql", explanation="  ", improvement="Read more")


def test_the_transcript_stays_out_of_repr() -> None:
    assert "Secret" not in repr(SessionMessageView(seq=2, role="candidate", text="Secret answer"))
