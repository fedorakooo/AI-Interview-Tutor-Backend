"""Every request reads the account, so a change does not wait for the end of a token."""

from api_client import ApiClient, has_file, wait_until
from cv_pdf import build_cv_pdf
from test_database_roles import run

PROFILE = "/api/v1/user/me/"


def test_account_changes_act_on_the_next_request(api: ApiClient) -> None:
    admin, user = api.sign_up(), api.sign_up()
    run("core_app", f"UPDATE users SET role = 'PLATFORM_ADMIN' WHERE id = '{admin['id']}'")
    admin_token = api.log_in(admin["username"])["access_token"]
    tokens = api.log_in(user["username"])
    api.call("GET", PROFILE, token=tokens["access_token"])
    api.call("GET", PROFILE, token=tokens["refresh_token"], expect=401)

    for is_blocked, status in ((True, 403), (False, 401)):
        api.call("PATCH", f"/api/v1/user/{user['id']}", token=admin_token, json={"is_blocked": is_blocked})
        api.call("GET", PROFILE, token=tokens["access_token"], expect=status)

    api.call("GET", "/api/v1/users", token=admin_token)
    run("core_app", f"UPDATE users SET role = 'USER' WHERE id = '{admin['id']}'")
    api.call("GET", "/api/v1/users", token=admin_token, expect=403)


def test_cv_file_is_deleted_with_the_account(api: ApiClient) -> None:
    user, token = api.sign_up_verified()
    [workspace] = api.call("GET", "/api/v1/workspaces", token=token)
    api.upload_cv(token, workspace["id"], ("cv.pdf", build_cv_pdf(), "application/pdf"))
    assert has_file(f"cvs/{user['id']}/")
    api.call("DELETE", "/api/v1/user/me/", expect=204, token=token)
    wait_until(lambda: not has_file(f"cvs/{user['id']}/"), description="the deletion of the CV file", timeout=30)
