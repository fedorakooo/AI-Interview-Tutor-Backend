import pytest

from tests.integration_tests.candidate_profile.conftest import Cvs, code, completed, failed


@pytest.mark.parametrize("token", [None, "", "wrong"])
async def test_internal_routes_need_the_token(cvs: Cvs, token: str | None) -> None:
    correlation_id = await cvs.add_old(await cvs.person("robin"))
    for method in ("GET", "DELETE"):
        assert (await cvs.internal(method, correlation_id, token)).status_code == 401


async def test_access_token_of_a_user_does_not_open_internal_routes(cvs: Cvs) -> None:
    robin = await cvs.person("robin")
    correlation_id = await cvs.add_old(robin)
    headers = {"Authorization": f"Bearer {robin.access_token}"}
    response = await robin.client.get(f"/api/internal/cv-analyses/{correlation_id}", headers=headers)
    assert response.status_code == 401


async def test_analysis_is_returned_without_the_name(cvs: Cvs) -> None:
    correlation_id = await cvs.add_old(await cvs.person("robin"))
    response = await cvs.internal("GET", correlation_id)
    assert (response.status_code, response.json()) == (
        200,
        {"correlation_id": correlation_id, "status": "pending", "cv": None},
    )
    await cvs.start()
    await cvs.publish(completed(correlation_id))
    await cvs.wait_for_marker()
    found = (await cvs.internal("GET", correlation_id)).json()
    assert (found["status"], found["cv"]["specialization"]) == ("completed", "Backend Developer")
    assert found["cv"]["user_name"] is None


async def test_result_of_the_hiring_flow_is_kept_apart_and_can_be_erased(cvs: Cvs) -> None:
    hiring = await cvs.add_hiring_upload()
    assert code(await cvs.internal("GET", hiring)) == (404, "CV_NOT_FOUND")
    await cvs.start()
    for event in (failed(hiring), completed(hiring), completed(hiring, "Designer"), failed(hiring)):
        await cvs.publish(event)
    await cvs.wait_for_marker()
    found = (await cvs.internal("GET", hiring)).json()
    assert (found["status"], found["cv"]["specialization"]) == ("completed", "Backend Developer")

    assert (await cvs.internal("DELETE", hiring)).status_code == 204
    await cvs.publish(completed(hiring))
    await cvs.wait_for_marker()
    assert (await cvs.internal("GET", hiring)).status_code == 404
    [row] = await cvs.query("SELECT status, data FROM legacy_cv_results")
    assert (row.status, row.data) == ("erased", None)


async def test_result_that_comes_after_the_erasure_is_not_stored(cvs: Cvs) -> None:
    """The attempt is erased while the worker still analyzes its CV."""
    hiring = await cvs.add_hiring_upload()
    assert (await cvs.internal("DELETE", hiring)).status_code == 204
    await cvs.start()
    await cvs.publish(completed(hiring))
    await cvs.wait_for_marker()
    assert (await cvs.internal("GET", hiring)).status_code == 404
