from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from shared_models.messaging.send_email import REQUIRED_EMAIL_PARAMS, EmailTemplate, SendEmailRequested

SECRET_LINK = "https://example.com/reset?token=secret"


def request(**changes: Any) -> SendEmailRequested:
    fields = {
        "message_id": uuid4(),
        "to": "robin@example.com",
        "template": "password_reset",
        "params": {"link": SECRET_LINK},
        "category": "security",
    }
    return SendEmailRequested.model_validate({**fields, **changes})


def test_every_template_names_its_parameters() -> None:
    assert REQUIRED_EMAIL_PARAMS.keys() == set(EmailTemplate)


def test_repr_hides_the_address_and_the_link() -> None:
    text = repr(request())
    assert "password_reset" in text
    assert "secret" not in text and "robin" not in text


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"template": "workspace_invitation"}, "Missing parameters of workspace_invitation: workspace_name"),
        ({"params": {"link": "javascript:secret"}}, "absolute HTTP address"),
        ({"category": "unknown"}, "category"),
        ({"params": {"link": SECRET_LINK, "count": 5}}, "params.count"),
    ],
)
def test_invalid_request_is_refused_without_quoting_it(changes: dict[str, Any], reason: str) -> None:
    with pytest.raises(ValidationError) as error:
        request(**changes)
    assert reason in str(error.value)
    assert "secret" not in str(error.value) and "robin" not in str(error.value)
