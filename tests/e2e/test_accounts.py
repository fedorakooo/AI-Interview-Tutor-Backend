"""Platform Core owns the accounts, and the other services read them."""

from api_client import ApiClient, has_file, wait_until
from cv_pdf import build_cv_pdf
from test_database_roles import run

CORE_ROUTE, OLD_ROUTE = "/api/v1/user/me/", "/api/v1/privacy/export"


def test_account_changes_act_on_the_next_request_to_both_services(api: ApiClient) -> None:
    admin, user = api.sign_up(), api.sign_up()
    run("core_app", f"UPDATE users SET role = 'ADMIN' WHERE id = '{admin['id']}'")
    admin_token = api.log_in(admin["username"])["access_token"]
    tokens = api.log_in(user["username"])
    for route in (CORE_ROUTE, OLD_ROUTE):
        api.call("GET", route, token=tokens["access_token"])
        api.call("GET", route, token=tokens["refresh_token"], expect=401)

    for is_blocked, status in ((True, 403), (False, 401)):
        api.call("PATCH", f"/api/v1/user/{user['id']}", token=admin_token, json={"is_blocked": is_blocked})
        for route in (CORE_ROUTE, OLD_ROUTE):
            api.call("GET", route, token=tokens["access_token"], expect=status)

    for route in ("/api/v1/users", "/api/v1/admin/ops/feature-flags"):
        api.call("GET", route, token=admin_token)
    run("core_app", f"UPDATE users SET role = 'USER' WHERE id = '{admin['id']}'")
    for route in ("/api/v1/users", "/api/v1/admin/ops/feature-flags"):
        api.call("GET", route, token=admin_token, expect=403)


def test_cv_file_is_deleted_with_the_account(api: ApiClient) -> None:
    user = api.sign_up()
    token = api.log_in(user["username"])["access_token"]
    cv = ("cv.pdf", build_cv_pdf(), "application/pdf")
    api.call("POST", "/api/v1/user/me/cv/", expect=202, token=token, files={"file": cv})
    assert has_file(f"cvs/{user['id']}/")
    api.call("DELETE", "/api/v1/user/me/", expect=204, token=token)
    wait_until(lambda: not has_file(f"cvs/{user['id']}/"), description="the deletion of the CV file", timeout=30)
