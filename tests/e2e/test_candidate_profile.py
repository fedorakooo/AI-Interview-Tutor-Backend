from api_client import ApiClient, has_file, wait_until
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

    analyzed = api.upload_cv(token, workspace["id"], CV)
    assert (analyzed["status"], analyzed["data"]["specialization"]) == ("completed", CV_DATA["specialization"])

    api.call("DELETE", f"{url}/{analyzed['id']}", expect=204, token=token)
    api.call("GET", f"{url}/{analyzed['id']}", expect=404, token=token)
    wait_until(lambda: not has_file(f"cvs/{user['id']}/"), description="the deletion of the CV file", timeout=30)
