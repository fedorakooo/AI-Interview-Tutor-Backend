from uuid import uuid4

from tests.integration_tests.identity.conftest import Identity

DELETION_TASKS = "SELECT exchange, body FROM outbox_messages WHERE routing_key = 'user-deleted-stream'"


async def test_profile_update_changes_only_the_given_fields(identity: Identity) -> None:
    robin = await identity.sign_up()
    response = await robin.request("PATCH", "/user/me/", json={"first_name": " Martin ", "is_blocked": True})
    assert response.status_code == 200
    changed = response.json()
    assert (changed["first_name"], changed["email"], changed["is_blocked"]) == ("Martin", "robin@example.com", False)
    # The session stays open.
    assert (await robin.request("GET", "/user/me/")).json()["first_name"] == "Martin"
    assert await identity.audit() == []


async def test_deleted_account_is_gone_and_its_files_are_scheduled_for_deletion(identity: Identity) -> None:
    robin = await identity.sign_up()
    response = await robin.request("DELETE", "/user/me/")
    assert (response.status_code, response.content) == (204, b"")
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    assert (await robin.refresh()).status_code == 401
    assert await identity.query(DELETION_TASKS) == [("", {"user_id": str(robin.user_id), "event": "user_deleted"})]


async def test_account_with_retained_records_is_not_deleted(identity: Identity) -> None:
    robin = await identity.sign_up()
    await identity.query(
        "INSERT INTO organizations (id, name, owner_user_id) VALUES (:id, 'Retained', :owner)",
        id=uuid4(),
        owner=robin.user_id,
    )
    response = await robin.request("DELETE", "/user/me/")
    assert response.status_code == 409
    assert response.json()["detail"].startswith("Account is referenced by retained records")
    assert (await robin.request("GET", "/user/me/")).status_code == 200
    assert await identity.query(DELETION_TASKS) == []
