class PlanNotAvailableError(Exception):
    """The plan is for the other kind of workspace, or nobody can ask for it."""


class PlanTermsError(Exception):
    """The seats or the end of the plan do not fit the plan. The message tells what to change."""


class PlanRequiredError(Exception):
    """The organization has no plan in force, so it cannot add people."""


class SeatLimitReachedError(Exception):
    """Every seat of the plan is taken."""


class SeatsTakenError(Exception):
    """The plan would have fewer seats than the members and the invitations already take."""


class PlanRequestNotFoundError(Exception):
    pass


class PlanRequestNotOpenError(Exception):
    """The request was closed before."""
