from platform_core.billing.domain.errors import (
    PlanNotAvailableError,
    PlanRequestNotFoundError,
    PlanRequestNotOpenError,
    PlanRequiredError,
    PlanTermsError,
    SeatLimitReachedError,
    SeatsTakenError,
)
from platform_core.platform.http.errors import ErrorResponse, ErrorTable


class BillingUnavailableError(Exception):
    """Online payments do not exist yet. Step 6.8 adds them."""


BILLING_ERRORS: ErrorTable = {
    PlanNotAvailableError: ErrorResponse(409, "PLAN_NOT_AVAILABLE", "This workspace cannot have this plan"),
    PlanTermsError: ErrorResponse(422, "PLAN_TERMS_INVALID"),
    PlanRequiredError: ErrorResponse(409, "PLAN_REQUIRED", "The organization has no active plan"),
    SeatLimitReachedError: ErrorResponse(409, "SEAT_LIMIT_REACHED", "Every seat of the plan is taken"),
    SeatsTakenError: ErrorResponse(409, "SEATS_TAKEN", "The plan has fewer seats than the organization already uses"),
    PlanRequestNotFoundError: ErrorResponse(404, "PLAN_REQUEST_NOT_FOUND", "Plan request not found"),
    PlanRequestNotOpenError: ErrorResponse(409, "PLAN_REQUEST_NOT_OPEN", "The plan request is already closed"),
    BillingUnavailableError: ErrorResponse(503, "BILLING_UNAVAILABLE", "Billing is unavailable"),
}
