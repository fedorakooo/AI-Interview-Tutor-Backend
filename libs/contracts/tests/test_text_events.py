from uuid import UUID

import pytest
from pydantic import ValidationError
from shared_models.messaging import TextCompleted, TextCompletedPayload, TextRequested, TextTaskInput

TASK_ID = UUID(int=1)


def test_the_task_holds_only_the_id() -> None:
    assert TextRequested(task_id=TASK_ID).model_dump(mode="json") == {"task_id": str(TASK_ID)}


def test_the_texts_are_hidden_from_repr_and_errors() -> None:
    given = TextTaskInput(
        task_id=TASK_ID, workspace_id=TASK_ID, prompt_version="text-1", instructions="Secret", data="Secret"
    )
    payload = TextCompletedPayload(task_id=TASK_ID, text="Secret", prompt_version="text-1", model="openai:test")
    event = TextCompleted(payload=payload)
    assert TextCompleted.model_validate_json(event.model_dump_json()) == event
    assert "Secret" not in repr(given) + repr(event)
    body = event.model_dump(mode="json")
    body["payload"]["text"] = ["Secret"]
    with pytest.raises(ValidationError) as error:
        TextCompleted.model_validate(body)
    assert "Secret" not in str(error.value)


def test_an_empty_text_is_refused() -> None:
    with pytest.raises(ValidationError):
        TextCompletedPayload(task_id=TASK_ID, text="  ", prompt_version="text-1", model="openai:test")
