"""Who may do what in a workspace. A module that needs a new right adds it here."""

from datetime import timedelta
from enum import StrEnum, auto

from platform_core.workspaces.entities import WorkspaceKind, WorkspaceRole

INVITATION_LIFETIME = timedelta(days=7)
DEFAULT_RETENTION_DAYS = 365
# The transcripts and the texts of the reports of a person who left. A return before it keeps them.
FORMER_MEMBER_TEXTS_LIFETIME = timedelta(days=30)
CLOSED_ORGANIZATION_LIFETIME = timedelta(days=30)
PERSONAL_WORKSPACE_NAME = "Personal"


class Permission(StrEnum):
    VIEW = auto()
    MANAGE_SETTINGS = auto()
    VIEW_MEMBERS = auto()
    # Invite and remove people with the role "member".
    MANAGE_MEMBERS = auto()
    # Grant and take away the role "admin", and invite and remove admins.
    MANAGE_ADMINS = auto()
    # Transfer the ownership and close the organization.
    OWN_ORGANIZATION = auto()
    VIEW_BILLING = auto()
    # Ask the platform team for another plan.
    REQUEST_PLAN = auto()
    # Pay online, and change or cancel what is paid for.
    MANAGE_PAYMENTS = auto()
    # Every member has only their own CVs. Nobody reads the CV of another person.
    MANAGE_OWN_CVS = auto()
    # Create, edit, publish and archive the training templates. Every member sees the published ones.
    MANAGE_TEMPLATES = auto()
    # Take an interview and connect to it. Whether a member may start one alone is a setting of the organization.
    TAKE_INTERVIEWS = auto()


_PERMISSIONS = {
    (WorkspaceKind.PERSONAL, WorkspaceRole.OWNER): frozenset(
        {
            Permission.VIEW,
            Permission.MANAGE_SETTINGS,
            Permission.VIEW_MEMBERS,
            Permission.VIEW_BILLING,
            Permission.REQUEST_PLAN,
            Permission.MANAGE_PAYMENTS,
            Permission.MANAGE_OWN_CVS,
            Permission.TAKE_INTERVIEWS,
        }
    ),
    (WorkspaceKind.ORGANIZATION, WorkspaceRole.OWNER): frozenset(Permission),
    (WorkspaceKind.ORGANIZATION, WorkspaceRole.ADMIN): frozenset(
        {
            Permission.VIEW,
            Permission.MANAGE_SETTINGS,
            Permission.VIEW_MEMBERS,
            Permission.MANAGE_MEMBERS,
            Permission.VIEW_BILLING,
            Permission.MANAGE_PAYMENTS,
            Permission.MANAGE_OWN_CVS,
            Permission.MANAGE_TEMPLATES,
            Permission.TAKE_INTERVIEWS,
        }
    ),
    (WorkspaceKind.ORGANIZATION, WorkspaceRole.MEMBER): frozenset(
        {Permission.VIEW, Permission.MANAGE_OWN_CVS, Permission.TAKE_INTERVIEWS}
    ),
}


def is_allowed(kind: WorkspaceKind, role: WorkspaceRole, permission: Permission) -> bool:
    return permission in _PERMISSIONS.get((kind, role), frozenset())


def permission_over(role: WorkspaceRole) -> Permission:
    """The right that is needed to invite or remove a person with this role."""
    return Permission.MANAGE_MEMBERS if role == WorkspaceRole.MEMBER else Permission.MANAGE_ADMINS
