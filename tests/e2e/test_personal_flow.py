from api_client import PASSWORD, ApiClient, wait_until
from cv_pdf import build_cv_pdf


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
    assert api.call("GET", "/api/v1/billing/entitlements", token=access)["tier"] == "free"

    cv = ("cv.pdf", build_cv_pdf(), "application/pdf")
    upload = api.call("POST", "/api/v1/user/me/cv/", expect=202, token=access, files={"file": cv})
    assert upload["status"] == "pending"

    def finished_analysis() -> dict | None:
        params = {"correlation_id": upload["correlation_id"]}
        status = api.call("GET", "/api/v1/user/me/cv/status", token=access, params=params)
        return status if status["status"] in ("completed", "failed") else None

    analysis = wait_until(finished_analysis, description="the CV analysis", timeout=180)
    assert (analysis["status"], analysis["error_code"]) == ("completed", None)

    export = api.call("GET", "/api/v1/privacy/export", token=access)
    assert export["user"]["id"] == user["id"]
    assert [(item["correlation_id"], item["status"]) for item in export["cv_uploads"]] == [
        (upload["correlation_id"], "completed")
    ]
    api.assert_llm_requests_expected()

    api.call("POST", "/api/v1/auth/logout", data={"refresh_token": refreshed["refresh_token"]})
    api.call("POST", "/api/v1/auth/refresh", expect=401, data={"refresh_token": refreshed["refresh_token"]})
