from tests.integration_tests.identity.conftest import Identity


async def test_profile_update_changes_only_the_given_fields(identity: Identity) -> None:
    robin = await identity.sign_up()
    response = await robin.request("PATCH", "/user/me/", json={"first_name": " Martin ", "is_blocked": True})
    assert response.status_code == 200
    changed = response.json()
    assert (changed["first_name"], changed["email"], changed["is_blocked"]) == ("Martin", "robin@example.com", False)
    # The session stays open.
    assert (await robin.request("GET", "/user/me/")).json()["first_name"] == "Martin"
    assert await identity.audit() == []


async def test_deleted_account_is_gone(identity: Identity) -> None:
    robin = await identity.sign_up()
    response = await robin.request("DELETE", "/user/me/")
    assert (response.status_code, response.content) == (204, b"")
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    assert (await robin.refresh()).status_code == 401
