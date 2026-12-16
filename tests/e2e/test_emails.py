"""Platform Core decides who gets an email, and the worker keeps only the fact of the delivery."""

from api_client import ApiClient, wait_until
from test_database_roles import run

PREFERENCES = "/api/v1/user/me/notification-preferences"


def test_security_email_ignores_the_preferences_and_leaves_no_secret(api: ApiClient) -> None:
    user, token = api.sign_up_verified()
    preferences = api.call("GET", PREFERENCES, token=token)
    all_off = {name: False if name.startswith("email_") else value for name, value in preferences.items()}
    assert api.call("PUT", PREFERENCES, token=token, json=all_off) == all_off

    api.call("POST", "/api/v1/auth/reset-password", data={"email": user["email"]})
    reset_token = api.wait_for_email_token(user["email"], "Reset your password")

    def is_recorded() -> bool:
        statement = "SELECT count(*) FILTER (WHERE template = 'password_reset' AND status = 'sent') FROM deliveries"
        return run("notification_app", "SET search_path = notification", statement)[0][0] > 0

    wait_until(is_recorded, description="the delivery record", timeout=10)
    journal = str(run("notification_app", "SELECT to_jsonb(d)::text FROM notification.deliveries d"))
    outbox = str(run("core_app", "SELECT to_jsonb(o)::text FROM outbox_messages o WHERE published_at IS NOT NULL"))
    for stored in (journal, outbox):
        assert reset_token not in stored
        assert user["email"] not in stored and "token=" not in stored

    api.call("POST", f"/api/v1/auth/reset-password/{reset_token}", json={"new_password": "E2e-Passw0rd-2"})
