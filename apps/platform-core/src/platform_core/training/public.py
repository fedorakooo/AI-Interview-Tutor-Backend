"""What the other modules may use from Training."""

from platform_core.training.adapters.published_versions import get_published_version
from platform_core.training.application.interfaces import (
    CreatedSession,
    IInterviewSessions,
    NewInterviewSession,
    PublishedTemplateVersion,
)
from platform_core.training.domain.errors import (
    ActiveSessionError,
    IdempotencyConflictError,
    SelfTrainingDisabledError,
    SessionCvNotAcceptedError,
    SessionCvRequiredError,
    TemplateArchivedError,
    TemplateChoiceFixedError,
    TemplateChoiceRequiredError,
    TemplateVersionNotFoundError,
)
from platform_core.training.domain.session import SessionSource, SessionStatus

__all__ = [
    "ActiveSessionError",
    "CreatedSession",
    "IInterviewSessions",
    "IdempotencyConflictError",
    "NewInterviewSession",
    "PublishedTemplateVersion",
    "SelfTrainingDisabledError",
    "SessionCvNotAcceptedError",
    "SessionCvRequiredError",
    "SessionSource",
    "SessionStatus",
    "TemplateArchivedError",
    "TemplateChoiceFixedError",
    "TemplateChoiceRequiredError",
    "TemplateVersionNotFoundError",
    "get_published_version",
]
