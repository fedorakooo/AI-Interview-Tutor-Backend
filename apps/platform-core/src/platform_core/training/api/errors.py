from platform_core.platform.http.errors import ErrorResponse, ErrorTable
from platform_core.training.application.pasted_text import MAX_TEXT_LENGTH
from platform_core.training.domain.errors import (
    ActiveSessionError,
    DraftLimitReachedError,
    DraftNotReviewedError,
    DraftTextEmptyError,
    DraftTextTooLongError,
    DraftUnavailableError,
    EmptyDraftError,
    EvidenceDoesNotFitError,
    IdempotencyConflictError,
    InterviewDraftNotFoundError,
    SelfTrainingDisabledError,
    SessionCvNotAcceptedError,
    SessionCvRequiredError,
    SessionExpiredError,
    SessionFinishedError,
    SessionKeptByOrganizationError,
    SessionNotFinishedError,
    SessionNotFoundError,
    TemplateArchivedError,
    TemplateChoiceFixedError,
    TemplateChoiceRequiredError,
    TemplateDraftNotFoundError,
    TemplateNotFoundError,
    TemplateVersionNotFoundError,
    UnknownDraftTopicError,
)

TRAINING_ERRORS: ErrorTable = {
    TemplateNotFoundError: ErrorResponse(404, "TRAINING_TEMPLATE_NOT_FOUND", "Training template not found"),
    TemplateVersionNotFoundError: ErrorResponse(
        404, "TRAINING_TEMPLATE_VERSION_NOT_FOUND", "Training template version not found"
    ),
    TemplateDraftNotFoundError: ErrorResponse(
        404, "TRAINING_TEMPLATE_DRAFT_NOT_FOUND", "The template has no unpublished changes"
    ),
    DraftNotReviewedError: ErrorResponse(
        409, "TRAINING_TEMPLATE_DRAFT_NOT_REVIEWED", "Check the generated draft and save it before the publication"
    ),
    TemplateArchivedError: ErrorResponse(409, "TRAINING_TEMPLATE_ARCHIVED", "The template is in the archive"),
    TemplateChoiceRequiredError: ErrorResponse(
        422, "TRAINING_TEMPLATE_CHOICE_REQUIRED", "Choose the level and the language of the interview"
    ),
    TemplateChoiceFixedError: ErrorResponse(
        422, "TRAINING_TEMPLATE_CHOICE_FIXED", "The template already sets the level and the language"
    ),
    EvidenceDoesNotFitError: ErrorResponse(422, "TRAINING_TEMPLATE_EVIDENCE_DOES_NOT_FIT"),
    EmptyDraftError: ErrorResponse(
        422, "TRAINING_TEMPLATE_TEXT_UNSUITABLE", "The text gives no topics for a technical interview"
    ),
    DraftTextEmptyError: ErrorResponse(422, "INTERVIEW_TEXT_EMPTY", "Paste the description of the job"),
    DraftTextTooLongError: ErrorResponse(
        422, "INTERVIEW_TEXT_TOO_LONG", f"The text is longer than {MAX_TEXT_LENGTH} characters"
    ),
    DraftLimitReachedError: ErrorResponse(
        429, "DRAFT_LIMIT_REACHED", "Too many drafts. Try again later", fields=("available_at",)
    ),
    InterviewDraftNotFoundError: ErrorResponse(
        404, "INTERVIEW_DRAFT_NOT_FOUND", "The draft is not available. Create a new one"
    ),
    UnknownDraftTopicError: ErrorResponse(422, "INTERVIEW_DRAFT_TOPIC_UNKNOWN", "Choose among the topics of the draft"),
    DraftUnavailableError: ErrorResponse(
        503, "TRAINING_TEMPLATE_DRAFT_UNAVAILABLE", "The draft was not created. Try again later"
    ),
    SessionNotFoundError: ErrorResponse(404, "INTERVIEW_SESSION_NOT_FOUND", "Interview session not found"),
    SessionExpiredError: ErrorResponse(409, "INTERVIEW_SESSION_EXPIRED", "The interview did not start in time"),
    SessionFinishedError: ErrorResponse(409, "INTERVIEW_SESSION_FINISHED", "The interview has ended"),
    SessionNotFinishedError: ErrorResponse(409, "INTERVIEW_SESSION_NOT_FINISHED", "Finish the interview first"),
    SessionKeptByOrganizationError: ErrorResponse(
        403, "INTERVIEW_KEPT_BY_ORGANIZATION", "Only an interview of the personal workspace can be deleted"
    ),
    ActiveSessionError: ErrorResponse(
        409, "INTERVIEW_SESSION_ACTIVE", "Finish the active interview first", fields=("active_session_id",)
    ),
    SelfTrainingDisabledError: ErrorResponse(
        403, "SELF_TRAINING_DISABLED", "The organization has turned self-training off"
    ),
    IdempotencyConflictError: ErrorResponse(
        409, "IDEMPOTENCY_KEY_REUSED", "The Idempotency-Key was used for another request"
    ),
    SessionCvRequiredError: ErrorResponse(422, "INTERVIEW_CV_REQUIRED", "This template needs a CV"),
    SessionCvNotAcceptedError: ErrorResponse(422, "INTERVIEW_CV_NOT_ACCEPTED", "This template takes no CV"),
}
