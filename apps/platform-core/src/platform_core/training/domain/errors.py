from datetime import datetime
from uuid import UUID


class TemplateNotFoundError(Exception):
    """The template does not exist, or the person may not see it. The answer never tells which."""


class TemplateVersionNotFoundError(Exception):
    pass


class TemplateDraftNotFoundError(Exception):
    """Everything in the template is already published."""


class DraftNotReviewedError(Exception):
    """The draft comes from a model, and nobody has saved it after a check."""


class TemplateArchivedError(Exception):
    pass


class TemplateChoiceRequiredError(Exception):
    """A catalogue template serves every level and language, so the person must choose them."""


class TemplateChoiceFixedError(Exception):
    """The version of an organization sets the level and the language."""


class EvidenceDoesNotFitError(Exception):
    """The required topics need more evidence than the interview has questions, so its report has no overall score."""

    def __init__(self, required_evidence: int, question_count: int) -> None:
        super().__init__(
            f"The required topics need {required_evidence} answers with evidence, but the interview has only "
            f"{question_count} questions. Add questions or lower the evidence"
        )


class SessionNotFoundError(Exception):
    """There is no such session, or it belongs to another person or workspace. The answer never tells which."""


class SessionExpiredError(Exception):
    """The interview did not start in time."""


class SessionFinishedError(Exception):
    """The interview has ended, so nobody can connect to it again."""


class SessionNotFinishedError(Exception):
    """The interview can still start or go on, so it cannot be deleted yet."""


class SessionKeptByOrganizationError(Exception):
    """An organization keeps the results of its members until the end of their term."""


class SelfTrainingDisabledError(Exception):
    """The organization does not let its members start interviews on their own."""


class ActiveSessionError(Exception):
    """A person has one active interview in a workspace at a time."""

    def __init__(self, active_session_id: UUID) -> None:
        super().__init__()
        self.active_session_id = active_session_id


class IdempotencyConflictError(Exception):
    """The key was already used for another request."""


class SessionCvRequiredError(Exception):
    """The template needs a CV, and the request has none."""


class SessionCvNotAcceptedError(Exception):
    """The template takes no CV, and the request has one."""


class EmptyDraftError(Exception):
    """The text gives no topic for an interview."""


class DraftTextEmptyError(Exception):
    pass


class DraftTextTooLongError(Exception):
    pass


class DraftLimitReachedError(Exception):
    """The person asked for too many drafts in a short time, in all workspaces together."""

    def __init__(self, available_at: datetime) -> None:
        super().__init__()
        self.available_at = available_at.isoformat()


class InterviewDraftNotFoundError(Exception):
    """The draft is unknown, foreign, expired or already used. The answer never tells which."""


class UnknownDraftTopicError(Exception):
    """The person can only choose among the topics of the draft."""


class DraftUnavailableError(Exception):
    """The model did not give a usable answer in time. A repeat can help."""
