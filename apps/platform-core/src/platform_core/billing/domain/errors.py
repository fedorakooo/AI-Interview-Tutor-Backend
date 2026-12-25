class PlanNotAvailableError(Exception):
    """The plan is for the other kind of workspace, or nobody can ask for it."""


class PlanTermsError(Exception):
    """The seats or the end of the plan do not fit the plan. The message tells what to change."""


class PlanRequiredError(Exception):
    """The workspace has no plan in force, so it cannot start interviews, and an organization cannot add people."""


class SeatLimitReachedError(Exception):
    """Every seat of the plan is taken."""


class SeatsTakenError(Exception):
    """The plan would have fewer seats than the members and the invitations already take."""


class PlanRequestNotFoundError(Exception):
    pass


class PlanRequestNotOpenError(Exception):
    """The request was closed before."""


class UsageLimitExceededError(Exception):
    """The period has fewer free interviews than the operation needs."""


class QuizLimitExceededError(Exception):
    """Every quiz of the period is used."""


class TrialNotActivatedError(Exception):
    """The trial starts to work after the owner verifies the email."""


class OperationConflictError(Exception):
    """The operation already holds an interview of another workspace."""


class ReservationNotFoundError(Exception):
    """The operation never reserved anything, or its workspace was deleted."""


class PaymentsUnavailableError(Exception):
    """No payment provider is configured, or the plan has no price."""


class PaymentProviderError(Exception):
    """The provider did not answer or refused the request."""


class PaymentBusyError(Exception):
    """Another operation with the payments of this workspace has not finished in time."""


class InvalidWebhookError(Exception):
    """The message is not from the provider, or it is too old."""


class PaidOnlineError(Exception):
    """The workspace already pays for a subscription, which only the provider changes."""


class PlanAlreadyActiveError(Exception):
    """The platform team gave the plan, and it has not ended."""


class PaymentInProgressError(Exception):
    """The previous payment page was paid, and the provider has not reported it yet."""


class NoPaidSubscriptionError(Exception):
    """The workspace has no online subscription that allows this change."""


class PaymentOverdueError(Exception):
    """The last payment failed, so the subscription cannot grow or shrink."""


class SeatsNotPaidError(Exception):
    """The payment for the added seats failed, so the number of seats has not changed."""


class SeatsNotRestoredError(Exception):
    """After a failed payment, the provider did not confirm that it has the old number of seats again."""


class PaymentIssueNotFoundError(Exception):
    pass
