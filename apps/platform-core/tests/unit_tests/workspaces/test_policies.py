import pytest

from platform_core.workspaces.entities import WorkspaceKind, WorkspaceRole
from platform_core.workspaces.policies import Permission, get_permission_over, is_allowed

EVERYBODY = {WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.MEMBER}
MANAGERS = {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}
OWNER = {WorkspaceRole.OWNER}


@pytest.mark.parametrize(
    ("permission", "in_organization", "in_personal"),
    [
        (Permission.VIEW, EVERYBODY, OWNER),
        (Permission.MANAGE_SETTINGS, MANAGERS, OWNER),
        (Permission.VIEW_MEMBERS, MANAGERS, OWNER),
        (Permission.MANAGE_MEMBERS, MANAGERS, set()),
        (Permission.MANAGE_ADMINS, OWNER, set()),
        (Permission.OWN_ORGANIZATION, OWNER, set()),
        (Permission.VIEW_BILLING, MANAGERS, OWNER),
        (Permission.REQUEST_PLAN, OWNER, OWNER),
        (Permission.MANAGE_PAYMENTS, MANAGERS, OWNER),
        (Permission.MANAGE_OWN_CVS, EVERYBODY, OWNER),
        (Permission.MANAGE_TEMPLATES, MANAGERS, set()),
        (Permission.TAKE_INTERVIEWS, EVERYBODY, OWNER),
    ],
)
def test_roles_have_the_rights_of_the_specification(
    permission: Permission, in_organization: set[WorkspaceRole], in_personal: set[WorkspaceRole]
) -> None:
    def allowed(kind: WorkspaceKind) -> set[WorkspaceRole]:
        return {role for role in WorkspaceRole if is_allowed(kind, role, permission)}

    assert allowed(WorkspaceKind.ORGANIZATION) == in_organization
    assert allowed(WorkspaceKind.PERSONAL) == in_personal


def test_only_ordinary_members_are_managed_by_admins() -> None:
    assert get_permission_over(WorkspaceRole.MEMBER) == Permission.MANAGE_MEMBERS
    assert {get_permission_over(role) for role in MANAGERS} == {Permission.MANAGE_ADMINS}
