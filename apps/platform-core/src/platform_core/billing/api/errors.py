from platform_core.billing.domain.errors import (
    InvalidWebhookError,
    NoPaidSubscriptionError,
    OperationConflictError,
    PaidOnlineError,
    PaymentBusyError,
    PaymentInProgressError,
    PaymentIssueNotFoundError,
    PaymentOverdueError,
    PaymentProviderError,
    PaymentsUnavailableError,
    PlanAlreadyActiveError,
    PlanNotAvailableError,
    PlanRequestNotFoundError,
    PlanRequestNotOpenError,
    PlanRequiredError,
    PlanTermsError,
    QuizLimitExceededError,
    SeatLimitReachedError,
    SeatsNotPaidError,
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
    QuizLimitExceededError: ErrorResponse(409, "QUIZ_LIMIT_EXCEEDED", "Every quiz of the period is used"),
    TrialNotActivatedError: ErrorResponse(403, "EMAIL_NOT_VERIFIED", "Verify your email to start the trial"),
    OperationConflictError: ErrorResponse(409, "OPERATION_CONFLICT", "The operation belongs to another workspace"),
    PaymentsUnavailableError: ErrorResponse(503, "PAYMENTS_UNAVAILABLE", "This cannot be paid online"),
    PaymentProviderError: ErrorResponse(502, "PAYMENT_PROVIDER_ERROR", "The payment provider is unavailable"),
    PaymentBusyError: ErrorResponse(503, "PAYMENT_BUSY", "Another payment operation has not finished, try again"),
    InvalidWebhookError: ErrorResponse(400, "WEBHOOK_INVALID", "The message is not from the payment provider"),
    PaidOnlineError: ErrorResponse(409, "PAID_ONLINE", "The workspace already pays for a subscription online"),
    PlanAlreadyActiveError: ErrorResponse(409, "PLAN_ALREADY_ACTIVE", "The current plan has not ended yet"),
    PaymentInProgressError: ErrorResponse(409, "PAYMENT_IN_PROGRESS", "The last payment is still being confirmed"),
    NoPaidSubscriptionError: ErrorResponse(409, "NO_PAID_SUBSCRIPTION", "There is no online subscription to change"),
    PaymentOverdueError: ErrorResponse(409, "PAYMENT_OVERDUE", "Pay the last invoice first"),
    SeatsNotPaidError: ErrorResponse(402, "SEATS_NOT_PAID", "The payment for the added seats failed"),
    PaymentIssueNotFoundError: ErrorResponse(404, "PAYMENT_ISSUE_NOT_FOUND", "Payment issue not found"),
    BillingUnavailableError: ErrorResponse(503, "BILLING_UNAVAILABLE", "Billing is unavailable"),
}
