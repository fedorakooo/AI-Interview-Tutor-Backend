import pytest

from tests.integration_tests.identity.conftest import Identity

URL = "/user/me/notification-preferences"
DEFAULTS = {
    "email_product": True,
    "email_marketing": False,
    "email_interview_complete": True,
    "email_plan_ready": True,
    "email_weekly_digest": True,
    "in_app": True,
    "quiet_hours_start": None,
    "quiet_hours_end": None,
}
ALL_EMAILS_OFF = {name: False for name in DEFAULTS if name.startswith("email_")}


async def test_preferences_start_with_the_defaults_and_belong_to_one_user(identity: Identity) -> None:
    robin, sparrow = await identity.sign_up("robin"), await identity.sign_up("sparrow")
    assert (await robin.request("GET", URL)).json() == DEFAULTS
    for hours in ({"quiet_hours_start": 22, "quiet_hours_end": 7}, {}):
        changed = {**DEFAULTS, **ALL_EMAILS_OFF, **hours}
        response = await robin.request("PUT", URL, json=changed)
        assert (response.status_code, response.json()) == (200, changed)
        assert (await robin.request("GET", URL)).json() == changed
    assert (await sparrow.request("GET", URL)).json() == DEFAULTS


async def test_preferences_need_a_sign_in(identity: Identity) -> None:
    assert (await identity.client.get(f"/api/v1{URL}")).status_code == 401
    assert (await identity.client.put(f"/api/v1{URL}", json={})).status_code == 401


@pytest.mark.parametrize("hours", [(7, 7), (-1, 7), (22, 24)])
async def test_impossible_quiet_hours_are_rejected(identity: Identity, hours: tuple[int, int]) -> None:
    robin = await identity.sign_up()
    body = {"quiet_hours_start": hours[0], "quiet_hours_end": hours[1]}
    assert (await robin.request("PUT", URL, json=body)).status_code == 422


async def test_security_emails_ignore_the_preferences(identity: Identity) -> None:
    robin = await identity.sign_up()
    await robin.request("PUT", URL, json=ALL_EMAILS_OFF)
    await robin.request("POST", "/auth/verify-email")
    await identity.client.post("/api/v1/auth/reset-password", data={"email": "robin@example.com"})
    emails = [(item["template"], item["category"]) for item in await identity.emails()]
    assert emails[1:] == [("email_verification", "security"), ("password_reset", "security")]
