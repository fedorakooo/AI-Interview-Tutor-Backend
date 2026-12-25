import json
import zipfile
from io import BytesIO

import httpx
from api_client import PASSWORD, PLATFORM_CORE_URL, ApiClient, wait_until
from cv_pdf import build_cv_pdf
from scenario import CV_DATA


def test_personal_flow(api: ApiClient) -> None:
    user = api.sign_up()
    assert user["is_email_verified"] is False
    api.call("POST", "/api/v1/auth/token", expect=401, data={"username": user["username"], "password": f"{PASSWORD}x"})
    tokens = api.log_in(user["username"])

    email_token = api.wait_for_email_token(user["email"])
    api.call("POST", f"/api/v1/auth/verify-email/{email_token}")

    refreshed = api.call("POST", "/api/v1/auth/refresh", data={"refresh_token": tokens["refresh_token"]})
    assert refreshed["refresh_token"] != tokens["refresh_token"]
    api.call("POST", "/api/v1/auth/refresh", expect=401, data={"refresh_token": tokens["refresh_token"]})
    access = refreshed["access_token"]

    me = api.call("GET", "/api/v1/user/me/", token=access)
    assert (me["id"], me["is_email_verified"]) == (user["id"], True)
    [workspace] = api.call("GET", "/api/v1/workspaces", token=access)
    entitlements = api.call("GET", f"/api/v1/workspaces/{workspace['id']}/billing/entitlements", token=access)
    assert (entitlements["plan"], entitlements["interviews"]["limit"]) == ("trial", 3)

    pdf = build_cv_pdf()
    analysis = api.upload_cv(access, workspace["id"], ("cv.pdf", pdf, "application/pdf"))
    assert (analysis["status"], analysis["error_code"]) == ("completed", None)

    export = "/api/v1/user/me/data-export"
    api.call("POST", export, expect=202, token=access)
    wait_until(
        lambda: api.call("GET", export, token=access)["status"] == "ready",
        description="the copy of the data",
        timeout=60,
    )
    link = api.call("POST", f"{export}/link", expect=201, token=access)
    # The link works without a sign-in.
    archive = httpx.get(f"{PLATFORM_CORE_URL}{link['path']}", timeout=60, trust_env=False)
    assert archive.status_code == 200
    with zipfile.ZipFile(BytesIO(archive.content)) as files:
        data = json.loads(files.read("data.json"))
        [cv] = data["cvs"]
        assert files.read(cv["file"]) == pdf
    assert (data["profile"]["id"], cv["id"]) == (user["id"], analysis["id"])
    assert cv["data"]["specialization"] == CV_DATA["specialization"]
    api.assert_llm_requests_expected()

    api.call("POST", "/api/v1/auth/logout", data={"refresh_token": refreshed["refresh_token"]})
    api.call("POST", "/api/v1/auth/refresh", expect=401, data={"refresh_token": refreshed["refresh_token"]})
