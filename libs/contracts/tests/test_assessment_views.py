from uuid import UUID

import pytest
from pydantic import ValidationError
from shared_models.assessment import SessionResultView

QUOTE = {"event_seq": 3, "start": 4, "end": 7, "text": "GIL"}


def payload(quote: dict[str, object]) -> dict[str, object]:
    return {
        "session_id": str(UUID(int=1)),
        "template_version": 1,
        "messages": [{"seq": 3, "role": "candidate", "text": "The GIL"}],
        "evidence": [
            {
                "focus_id": "python_core",
                "question_seq": 2,
                "answer_seq": 3,
                "level": "strong",
                "matched_signals": [],
                "quotes": [quote],
                "reasoning": "Clear explanation.",
                "is_assisted": False,
            }
        ],
        "coverage": [{"focus_id": "python_core", "covered_must_cover": ["GIL"]}],
    }


def test_result_round_trips_through_json() -> None:
    result = SessionResultView.model_validate(payload(QUOTE))

    assert SessionResultView.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("changes", [{"start": 4, "end": 4, "text": "G"}, {"start": 4, "end": 9}])
def test_quote_span_must_match_text(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SessionResultView.model_validate(payload(QUOTE | changes))
