from platform_core.platform.http.errors import ErrorResponse, ErrorTable


class WorkspaceNotFoundError(Exception):
    """The workspace does not exist, is closed, or the user does not belong to it. The answer never tells which."""


class WorkspaceAccessDeniedError(Exception):
    """The user belongs to the workspace, but the role does not allow the action."""


class PersonalWorkspaceSettingError(Exception):
    """Only organizations have this setting."""


class OrganizationExistsError(Exception):
    """The installation is configured for one organization and has it already."""


class MemberNotFoundError(Exception):
    pass


class AlreadyMemberError(Exception):
    pass


class OwnerRequiredError(Exception):
    """The change would leave the organization without its owner."""


class InvitationNotFoundError(Exception):
    pass


class InvitationAlreadyExistsError(Exception):
    pass


class InvitationNotPendingError(Exception):
    """The invitation was accepted or revoked."""


class InvitationExpiredError(Exception):
    pass


class InvitationEmailMismatchError(Exception):
    """The invitation was sent to another address."""


class EmailNotVerifiedError(Exception):
    """The user has not proven that the address of the invitation belongs to them."""


WORKSPACE_ERRORS: ErrorTable = {
    WorkspaceNotFoundError: ErrorResponse(404, "WORKSPACE_NOT_FOUND", "Workspace not found"),
    WorkspaceAccessDeniedError: ErrorResponse(403, "WORKSPACE_ACCESS_DENIED", "Insufficient workspace permissions"),
    PersonalWorkspaceSettingError: ErrorResponse(
        409, "PERSONAL_WORKSPACE_SETTING", "A personal workspace does not have this setting"
    ),
    OrganizationExistsError: ErrorResponse(
        409, "ORGANIZATION_EXISTS", "This installation already has its only organization"
    ),
    MemberNotFoundError: ErrorResponse(404, "MEMBER_NOT_FOUND", "Member not found"),
    AlreadyMemberError: ErrorResponse(409, "ALREADY_MEMBER", "The user is already a member"),
    OwnerRequiredError: ErrorResponse(409, "OWNER_REQUIRED", "Transfer the ownership before this change"),
    InvitationNotFoundError: ErrorResponse(404, "INVITATION_NOT_FOUND", "Invitation not found"),
    InvitationAlreadyExistsError: ErrorResponse(
        409, "INVITATION_ALREADY_EXISTS", "This address already has an active invitation"
    ),
    InvitationNotPendingError: ErrorResponse(409, "INVITATION_NOT_PENDING", "The invitation was used or revoked"),
    InvitationExpiredError: ErrorResponse(410, "INVITATION_EXPIRED", "The invitation has expired"),
    InvitationEmailMismatchError: ErrorResponse(
        403, "INVITATION_EMAIL_MISMATCH", "The invitation was sent to another email"
    ),
    EmailNotVerifiedError: ErrorResponse(403, "EMAIL_NOT_VERIFIED", "Verify your email before accepting"),
}
