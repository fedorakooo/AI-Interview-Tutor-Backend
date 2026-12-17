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


class TrialNotActivatedError(Exception):
    """The trial starts to work after the owner verifies the email."""


class OperationConflictError(Exception):
    """The operation already holds an interview of another workspace."""


class ReservationNotFoundError(Exception):
    """The operation never reserved anything, or its workspace was deleted."""
