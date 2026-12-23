import pytest
from shared_models.messaging.send_email import REQUIRED_EMAIL_PARAMS, EmailTemplate
from src.application.templates import TEMPLATES, render

LINK = "https://example.com/page?token=a&b=1"


def params_of(template: EmailTemplate) -> dict[str, str]:
    values = {name: f"value of {name}" for name in REQUIRED_EMAIL_PARAMS[template]}
    return {**values, "link": LINK} if "link" in values else values


@pytest.mark.parametrize("template", EmailTemplate)
def test_every_template_uses_exactly_its_required_parameters(template: EmailTemplate) -> None:
    params = params_of(template)
    email = render(template, params)
    assert email.subject and "{" not in email.subject + email.text
    for name, value in params.items():
        assert value in email.subject + email.text, name
    assert bool(TEMPLATES[template].button) == ("link" in params)


def test_link_is_in_both_bodies() -> None:
    email = render(EmailTemplate.PASSWORD_RESET, {"link": LINK})
    assert f"Reset password: {LINK}" in email.text
    assert 'href="https://example.com/page?token=a&amp;b=1"' in email.html


def test_values_cannot_add_markup_headers_or_placeholders() -> None:
    name = 'Acme\r\nBcc: x <script>alert("1")</script> {link}'
    email = render(EmailTemplate.WORKSPACE_INVITATION, {"workspace_name": name, "link": LINK})
    assert "\n" not in email.subject and "\r" not in email.subject
    assert "<script>" not in email.html and "&lt;script&gt;" in email.html
    assert "{link}" in email.subject


def test_lines_of_a_template_become_paragraphs() -> None:
    email = render(EmailTemplate.PASSWORD_RESET, {"link": LINK})
    assert "reset your password.\n\nIf it was not you" in email.text
    assert "reset your password.</p><p>If it was not you" in email.html


def test_repr_hides_the_content() -> None:
    assert "token" not in repr(render(EmailTemplate.PASSWORD_RESET, {"link": LINK}))
