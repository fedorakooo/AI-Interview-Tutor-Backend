"""What the other modules may use from Training."""

from platform_core.training.adapters.expired_texts import take_expired_texts
from platform_core.training.adapters.published_versions import get_published_version
from platform_core.training.adapters.session_details import SessionDetails, get_session_details
from platform_core.training.adapters.session_history import (
    FinishedSession,
    SessionSummary,
    find_own_finished_sessions,
    find_own_sessions,
    get_own_session,
)
from platform_core.training.adapters.session_sources import (
    SourcedSession,
    count_self_trainings,
    find_sessions_by_source,
)
from platform_core.training.adapters.session_template import (
    SessionTemplate,
    get_catalogue_topic_names,
    get_session_template,
)
from platform_core.training.api.schemas import IdempotencyKey, SessionResponse
from platform_core.training.application.events import InterviewSessionEnded, InterviewSessionEndedPayload
from platform_core.training.application.interfaces import (
    CreatedSession,
    IInterviewSessions,
    NewInterviewSession,
    PublishedTemplateVersion,
)
from platform_core.training.application.sessions import check_self_training
from platform_core.training.domain.errors import (
    ActiveSessionError,
    IdempotencyConflictError,
    SelfTrainingDisabledError,
    SessionCvNotAcceptedError,
    SessionCvRequiredError,
    SessionNotFoundError,
    TemplateArchivedError,
    TemplateChoiceFixedError,
    TemplateChoiceRequiredError,
    TemplateVersionNotFoundError,
)
from platform_core.training.domain.session import SessionSource, SessionStatus

__all__ = [
    "ActiveSessionError",
    "CreatedSession",
    "FinishedSession",
    "IInterviewSessions",
    "IdempotencyConflictError",
    "IdempotencyKey",
    "InterviewSessionEnded",
    "InterviewSessionEndedPayload",
    "NewInterviewSession",
    "PublishedTemplateVersion",
    "SelfTrainingDisabledError",
    "SessionCvNotAcceptedError",
    "SessionCvRequiredError",
    "SessionDetails",
    "SessionNotFoundError",
    "SessionResponse",
    "SessionSource",
    "SessionStatus",
    "SessionSummary",
    "SessionTemplate",
    "SourcedSession",
    "TemplateArchivedError",
    "TemplateChoiceFixedError",
    "TemplateChoiceRequiredError",
    "TemplateVersionNotFoundError",
    "check_self_training",
    "count_self_trainings",
    "find_own_finished_sessions",
    "find_own_sessions",
    "find_sessions_by_source",
    "get_catalogue_topic_names",
    "get_own_session",
    "get_published_version",
    "get_session_details",
    "get_session_template",
    "take_expired_texts",
]
