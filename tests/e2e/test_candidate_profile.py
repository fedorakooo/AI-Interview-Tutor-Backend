from uuid import uuid4

from api_client import PLATFORM_CORE_URL, ApiClient, has_file, wait_until
from cv_pdf import build_cv_pdf
from scenario import CV_DATA

CV = ("cv.pdf", build_cv_pdf(), "application/pdf")


def test_cv_of_a_workspace_from_the_consent_to_the_deletion(api: ApiClient) -> None:
    user, token = api.sign_up_verified()
    [workspace] = api.call("GET", "/api/v1/workspaces", token=token)
    url = f"/api/v1/workspaces/{workspace['id']}/cvs"
    refused = api.call("POST", url, expect=409, token=token, files={"file": CV})
    assert refused["code"] == "CV_CONSENT_REQUIRED"
    assert not has_file(f"cvs/{user['id']}/")

    [consent] = api.call("GET", "/api/v1/user/me/consents", token=token)
    accepted = {"kind": consent["kind"], "document_version": consent["document_version"]}
    api.call("POST", "/api/v1/user/me/consents", expect=201, token=token, json=accepted)
    cv = api.call("POST", url, expect=202, token=token, files={"file": CV})

    def finished() -> dict | None:
        found = api.call("GET", f"{url}/{cv['id']}", token=token)
        return found if found["status"] != "pending" else None

    analyzed = wait_until(finished, description="the CV analysis", timeout=180)
    assert (analyzed["status"], analyzed["data"]["specialization"]) == ("completed", CV_DATA["specialization"])

    api.call("DELETE", f"{url}/{cv['id']}", expect=204, token=token)
    api.call("GET", f"{url}/{cv['id']}", expect=404, token=token)
    wait_until(lambda: not has_file(f"cvs/{user['id']}/"), description="the deletion of the CV file", timeout=30)


def test_internal_routes_need_the_service_token(api: ApiClient) -> None:
    url = f"{PLATFORM_CORE_URL}/api/internal/cv-analyses/{uuid4()}"
    api.call("GET", url, expect=401)
    api.call("DELETE", url, expect=401)
