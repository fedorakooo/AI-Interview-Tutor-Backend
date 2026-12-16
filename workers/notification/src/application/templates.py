"""Texts of the emails from section 8 of docs/mvp-spec.md."""

from collections.abc import Mapping
from dataclasses import dataclass
from html import escape

from shared_models.messaging.send_email import EmailTemplate

from src.domain.entities import Email


@dataclass(frozen=True)
class Template:
    """``{name}`` is replaced with a parameter. ``button`` is the label of the link."""

    subject: str
    text: str
    button: str | None = None


TEMPLATES: Mapping[EmailTemplate, Template] = {
    EmailTemplate.EMAIL_VERIFICATION: Template(
        "Verify your email", "Confirm that this address belongs to your account.", "Verify email"
    ),
    EmailTemplate.PASSWORD_RESET: Template(
        "Reset your password",
        "We received a request to reset your password.\nIf it was not you, ignore this email.",
        "Reset password",
    ),
    EmailTemplate.WORKSPACE_INVITATION: Template(
        "Invitation to {workspace_name}",
        "You are invited to join {workspace_name} in AI Interview Tutor.\n"
        "Sign in with this email address to accept the invitation.",
        "Accept invitation",
    ),
    EmailTemplate.INTERVIEW_POOL_USED: Template(
        "{workspace_name} has used {percent}% of its interviews",
        "{workspace_name} has used {percent}% of the interviews that its plan includes.",
        "View usage",
    ),
    EmailTemplate.PLAN_EXPIRING: Template(
        "The plan of {workspace_name} ends soon", "The plan of {workspace_name} ends on {expires_on}.", "View plan"
    ),
    EmailTemplate.REPORT_READY: Template(
        "Your interview report is ready", "The report of your interview is ready.", "View report"
    ),
    EmailTemplate.ASSIGNMENT_CREATED: Template(
        "New assignment: {assignment_title}",
        "{workspace_name} assigned you a practice interview: {assignment_title}.\nComplete it by {due_at}.",
        "View assignment",
    ),
    EmailTemplate.ASSIGNMENT_DUE_SOON: Template(
        "Due soon: {assignment_title}",
        "Your practice interview in {workspace_name} is due soon: {assignment_title}.\nComplete it by {due_at}.",
        "View assignment",
    ),
    EmailTemplate.ASSIGNMENT_FINISHED: Template(
        "Assignment finished: {assignment_title}",
        "The assignment {assignment_title} in {workspace_name} is over: everyone completed it, or it has expired.",
        "View results",
    ),
    EmailTemplate.ACCOUNT_DELETION_SCHEDULED: Template(
        "Your account will be deleted soon",
        "Your account and its data will be deleted on {deletes_on}.\nSign in before this date to keep them.",
        "Sign in",
    ),
    # TEMP(step-5.12): the emails of the old hiring flow.
    EmailTemplate.ASSESSMENT_COMPLETED: Template(
        "An interview is complete", "A candidate completed an interview for {workspace_name}. The report is ready."
    ),
    EmailTemplate.CANDIDATE_FEEDBACK: Template("Feedback on your interview", "{text}"),
}


def render(template: EmailTemplate, params: Mapping[str, str]) -> Email:
    item = TEMPLATES[template]
    subject = " ".join(item.subject.format_map(params).split())
    paragraphs = [line.strip() for line in item.text.format_map(params).splitlines() if line.strip()]
    link = params["link"] if item.button else None
    return Email(
        subject=subject,
        text="\n\n".join([*paragraphs, *([f"{item.button}: {link}"] if link else [])]),
        html=_render_html(subject, paragraphs, item.button, link),
    )


def _render_html(title: str, paragraphs: list[str], button: str | None, link: str | None) -> str:
    body = "".join(f"<p>{escape(item)}</p>" for item in paragraphs)
    if button and link:
        body += (
            f'<p><a href="{escape(link)}" style="display:inline-block;padding:10px 16px;background:#2563eb;'
            f'color:#fff;text-decoration:none;border-radius:6px;">{escape(button)}</a></p>'
        )
    return (
        '<!DOCTYPE html><html lang="en"><body style="font-family:Arial,sans-serif;line-height:1.5;color:#111;">'
        f"<h2>{escape(title)}</h2>{body}"
        '<hr/><p style="color:#666;font-size:12px;">AI Interview Tutor</p></body></html>'
    )
