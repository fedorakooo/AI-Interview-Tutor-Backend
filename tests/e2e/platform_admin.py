from datetime import UTC, datetime, timedelta
from typing import Any

from api_client import ApiClient
from test_database_roles import run


def sign_up_platform_admin(api: ApiClient) -> str:
    """Create an administrator of the platform and return the access token. No route gives this role."""
    user = api.sign_up()
    run("core_app", f"UPDATE users SET role = 'PLATFORM_ADMIN' WHERE id = '{user['id']}'")
    return api.log_in(user["username"])["access_token"]


def next_year() -> str:
    return (datetime.now(UTC) + timedelta(days=365)).isoformat()


def give_team_plan(api: ApiClient, admin_token: str, workspace_id: str, seats: int) -> dict[str, Any]:
    return api.call(
        "PUT",
        f"/api/v1/billing/admin/workspaces/{workspace_id}/subscription",
        token=admin_token,
        json={"plan": "team", "seats": seats, "period_end": next_year()},
    )
