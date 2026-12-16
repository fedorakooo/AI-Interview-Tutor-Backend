from tests.integration_tests.identity.conftest import Identity

URL = "/user/me/consents"
CURRENT = {"kind": "cv_ai_provider", "document_version": "2026-12-16"}


async def test_consent_is_shown_after_it_is_accepted(identity: Identity) -> None:
    robin, boris = await identity.sign_up(), await identity.sign_up("boris")
    assert (await robin.request("GET", URL)).json() == [{**CURRENT, "accepted_at": None}]

    accepted = await robin.request("POST", URL, json=CURRENT)
    assert accepted.status_code == 201
    assert (await robin.request("GET", URL)).json() == [accepted.json()]
    # A repeat keeps the moment of the first acceptance.
    assert (await robin.request("POST", URL, json=CURRENT)).json() == accepted.json()
    assert (await boris.request("GET", URL)).json() == [{**CURRENT, "accepted_at": None}]


async def test_only_the_current_version_can_be_accepted(identity: Identity) -> None:
    robin = await identity.sign_up()
    response = await robin.request("POST", URL, json={**CURRENT, "document_version": "2020-01-01"})
    assert (response.status_code, response.json()["code"]) == (409, "CONSENT_VERSION_OUTDATED")
    assert (await robin.request("POST", URL, json={**CURRENT, "kind": "unknown"})).status_code == 422
    assert await identity.query("SELECT 1 FROM consents") == []


async def test_consents_need_a_session(identity: Identity) -> None:
    assert (await identity.client.get(f"/api/v1{URL}")).status_code == 401
