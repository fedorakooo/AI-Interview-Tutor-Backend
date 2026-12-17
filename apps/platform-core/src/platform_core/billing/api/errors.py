from platform_core.billing.domain.errors import (
    OperationConflictError,
    PlanNotAvailableError,
    PlanRequestNotFoundError,
    PlanRequestNotOpenError,
    PlanRequiredError,
    PlanTermsError,
    SeatLimitReachedError,
    SeatsTakenError,
    TrialNotActivatedError,
    UsageLimitExceededError,
)
from platform_core.platform.http.errors import ErrorResponse, ErrorTable


class BillingUnavailableError(Exception):
    """Online payments do not exist yet. Step 6.8 adds them."""


BILLING_ERRORS: ErrorTable = {
    PlanNotAvailableError: ErrorResponse(409, "PLAN_NOT_AVAILABLE", "This workspace cannot have this plan"),
    PlanTermsError: ErrorResponse(422, "PLAN_TERMS_INVALID"),
    PlanRequiredError: ErrorResponse(409, "PLAN_REQUIRED", "The workspace has no active plan"),
    SeatLimitReachedError: ErrorResponse(409, "SEAT_LIMIT_REACHED", "Every seat of the plan is taken"),
    SeatsTakenError: ErrorResponse(409, "SEATS_TAKEN", "The plan has fewer seats than the organization already uses"),
    PlanRequestNotFoundError: ErrorResponse(404, "PLAN_REQUEST_NOT_FOUND", "Plan request not found"),
    PlanRequestNotOpenError: ErrorResponse(409, "PLAN_REQUEST_NOT_OPEN", "The plan request is already closed"),
    UsageLimitExceededError: ErrorResponse(409, "USAGE_LIMIT_EXCEEDED", "Every interview of the period is used"),
    TrialNotActivatedError: ErrorResponse(403, "EMAIL_NOT_VERIFIED", "Verify your email to start the trial"),
    OperationConflictError: ErrorResponse(409, "OPERATION_CONFLICT", "The operation belongs to another workspace"),
    BillingUnavailableError: ErrorResponse(503, "BILLING_UNAVAILABLE", "Billing is unavailable"),
}
