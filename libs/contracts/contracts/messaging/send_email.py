from enum import StrEnum
from types import MappingProxyType
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class EmailTemplate(StrEnum):
    EMAIL_VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"
    WORKSPACE_INVITATION = "workspace_invitation"
    INTERVIEW_POOL_USED = "interview_pool_used"
    PLAN_EXPIRING = "plan_expiring"
    REPORT_READY = "report_ready"
    ASSIGNMENT_CREATED = "assignment_created"
    ASSIGNMENT_DUE_SOON = "assignment_due_soon"
    ASSIGNMENT_FINISHED = "assignment_finished"
    ACCOUNT_DELETION_SCHEDULED = "account_deletion_scheduled"


class EmailCategory(StrEnum):
    """Tells the sender whether the settings of the recipient apply. The worker delivers every category."""

    SECURITY = "security"
    # The email is the result of a direct action, such as an invitation, so the settings do not stop it.
    SERVICE = "service"
    NOTIFICATION = "notification"


# Dates are already formatted for the reader. A link is an absolute HTTP address.
REQUIRED_EMAIL_PARAMS = MappingProxyType(
    {
        EmailTemplate.EMAIL_VERIFICATION: frozenset({"link"}),
        EmailTemplate.PASSWORD_RESET: frozenset({"link"}),
        EmailTemplate.WORKSPACE_INVITATION: frozenset({"workspace_name", "link"}),
        EmailTemplate.INTERVIEW_POOL_USED: frozenset({"workspace_name", "percent", "link"}),
        EmailTemplate.PLAN_EXPIRING: frozenset({"workspace_name", "expires_on", "link"}),
        EmailTemplate.REPORT_READY: frozenset({"link"}),
        EmailTemplate.ASSIGNMENT_CREATED: frozenset({"workspace_name", "assignment_title", "due_at", "link"}),
        EmailTemplate.ASSIGNMENT_DUE_SOON: frozenset({"workspace_name", "assignment_title", "due_at", "link"}),
        EmailTemplate.ASSIGNMENT_FINISHED: frozenset({"workspace_name", "assignment_title", "link"}),
        EmailTemplate.ACCOUNT_DELETION_SCHEDULED: frozenset({"deletes_on", "link"}),
    }
)


class SendEmailRequested(BaseModel):
    """Task for the notification worker: deliver one email.

    ``params`` can hold a link with a token. Never log the message, and store it only until it is delivered. The
    address and the parameters are left out of ``repr`` and of validation errors for the same reason.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    message_id: UUID = Field(description="The worker sends a repeated message id only once.")
    to: str = Field(min_length=3, max_length=320, repr=False)
    template: EmailTemplate
    params: dict[str, str] = Field(repr=False)
    category: EmailCategory
    expires_at: AwareDatetime | None = Field(
        default=None, description="Exclusive delivery deadline, preserved across retries. Older tasks may omit it."
    )

    @model_validator(mode="after")
    def _check_params(self) -> "SendEmailRequested":
        if missing := REQUIRED_EMAIL_PARAMS[self.template] - self.params.keys():
            raise ValueError(f"Missing parameters of {self.template}: {', '.join(sorted(missing))}")
        if "link" in self.params and not self.params["link"].startswith(("https://", "http://")):
            raise ValueError("The link must be an absolute HTTP address")
        return self
