"""Architecture rule 7: the current contracts read the messages that earlier versions sent.

``message_samples`` holds bodies in the form that the services send, with invented values. The files are named
``<contract>.v<version>[.<case>].json``. A stored sample never changes: a message that looks like it can still wait
in a queue. When a contract changes, add a sample of the new form.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError, create_model
from shared_models.assessment import contracts as assessment_contracts
from shared_models.assessment.contracts import AssessmentEvent
from shared_models.messaging import (
    cv_analysis,
    cv_events,
    envelope,
    hiring_events,
    interview_events,
    quiz_events,
    report_events,
    send_email,
    text_events,
)
from shared_models.messaging.cv_analysis import CVAnalysisJobMessage
from shared_models.messaging.envelope import EventEnvelope

SAMPLES = sorted(Path(__file__).with_name("message_samples").glob("*.json"))
MODULES = (
    assessment_contracts,
    cv_analysis,
    cv_events,
    envelope,
    hiring_events,
    interview_events,
    quiz_events,
    report_events,
    send_email,
    text_events,
)


def is_message(contract: type[BaseModel]) -> bool:
    # pydantic adds EventEnvelope[Payload] to the module that uses it. The event class itself is the contract.
    return "[" not in contract.__name__ and (
        contract.__name__.endswith(("Message", "Requested"))
        or (issubclass(contract, AssessmentEvent | EventEnvelope) and contract is not AssessmentEvent)
    )


CONTRACTS: dict[str, type[BaseModel]] = {
    item.__name__: item
    for module in MODULES
    for item in vars(module).values()
    if isinstance(item, type) and issubclass(item, BaseModel) and is_message(item)
}


def find_problem(sample: Path, contract: type[BaseModel]) -> str | None:
    """Read the sample and compare the result, because pydantic ignores a field that was renamed or removed."""
    message = json.loads(sample.read_text(encoding="utf-8"))
    name = f"{contract.__module__}.{contract.__name__}"
    rule = "Rule 7: a contract reads the messages of its earlier versions."
    try:
        restored = contract.model_validate(message).model_dump(mode="json")
    except ValidationError as error:
        fields = sorted({".".join(map(str, item["loc"])) for item in error.errors()})
        return f"{sample.name} cannot be read by {name}. {rule} Rejected: {', '.join(fields)}"
    if lost := sorted(find_lost(message, restored)):
        return f"{sample.name} loses data in {name}. {rule} Lost: {', '.join(lost)}"
    return None


def find_lost(before: Any, after: Any, path: str = "") -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        return [
            lost
            for key, value in before.items()
            for lost in ([path + key] if key not in after else find_lost(value, after[key], f"{path}{key}."))
        ]
    return [] if before == after or is_same_time(before, after) else [path.rstrip(".")]


def is_same_time(before: Any, after: Any) -> bool:
    """Services write UTC both as ``+00:00`` and as ``Z``."""
    try:
        return datetime.fromisoformat(before) == datetime.fromisoformat(after)
    except (TypeError, ValueError):
        return False


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda path: path.stem)
def test_stored_message_is_readable(sample: Path) -> None:
    problem = find_problem(sample, CONTRACTS[sample.name.split(".")[0]])
    assert problem is None, problem


def test_every_message_has_a_sample() -> None:
    missing = CONTRACTS.keys() - {sample.name.split(".")[0] for sample in SAMPLES}
    assert not missing, f"Add a sample to message_samples for: {sorted(missing)}"


def get_sample(name: str) -> Path:
    return next(sample for sample in SAMPLES if sample.name == name)


def test_new_required_field_breaks_the_rule() -> None:
    changed = create_model("CVAnalysisJobMessage", __base__=CVAnalysisJobMessage, attempt_id=(str, ...))
    problem = find_problem(get_sample("CVAnalysisJobMessage.v1.json"), changed)
    assert problem == (
        f"CVAnalysisJobMessage.v1.json cannot be read by {changed.__module__}.CVAnalysisJobMessage."
        " Rule 7: a contract reads the messages of its earlier versions. Rejected: attempt_id"
    )


def test_renamed_optional_field_breaks_the_rule() -> None:
    fields = {
        "file_name" if name == "original_filename" else name: (field.annotation, field)
        for name, field in CVAnalysisJobMessage.model_fields.items()
    }
    changed: type[BaseModel] = create_model("CVAnalysisJobMessage", **fields)  # type: ignore[call-overload]
    problem = find_problem(get_sample("CVAnalysisJobMessage.v1.json"), changed)
    assert problem is not None
    assert problem.endswith("Lost: original_filename")
