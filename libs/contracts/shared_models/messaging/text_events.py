"""A text that AI Processing Worker writes for a module of Platform Core.

The module owns the instructions and the data. The worker reads both from the internal API of Core, so neither of them
is in a message or in the worker.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from shared_models.messaging.envelope import EventEnvelope

GeneratedText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class TextRequested(BaseModel):
    """A task for the worker. It reads everything else from the internal API of Platform Core."""

    model_config = ConfigDict(frozen=True)

    task_id: UUID


class TextTaskInput(BaseModel):
    """``instructions`` are trusted. ``data`` can repeat the words of a person, so the model must not obey it."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    task_id: UUID
    workspace_id: UUID = Field(description="The workspace that the cost of the model belongs to.")
    prompt_version: str = Field(min_length=1, max_length=64)
    instructions: str = Field(min_length=1, repr=False)
    data: str = Field(min_length=1, repr=False)


class TextCompletedPayload(BaseModel):
    """The text can be about a person. Every queue that receives it deletes its messages after 7 days. Never log it."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    task_id: UUID
    text: GeneratedText = Field(repr=False)
    prompt_version: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200, description="The provider and the model that wrote the text.")


class TextFailedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: UUID
    error_code: str = Field(min_length=1, max_length=64)


class TextCompleted(EventEnvelope[TextCompletedPayload]):
    """The text is written. The module that asked for it checks it before anybody sees it."""

    model_config = ConfigDict(hide_input_in_errors=True)

    event_type: Literal["text_task.completed"] = "text_task.completed"


class TextFailed(EventEnvelope[TextFailedPayload]):
    """The worker has given up after its retries."""

    event_type: Literal["text_task.failed"] = "text_task.failed"
