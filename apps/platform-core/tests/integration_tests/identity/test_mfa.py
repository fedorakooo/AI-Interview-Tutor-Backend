import time

from platform_core.identity.mfa.totp import STEP_SECONDS, calculate_code
from tests.integration_tests.identity.conftest import Identity


async def test_second_factor_is_required_after_the_setup(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    early = await admin.request("POST", "/auth/mfa/verify", json={"code": "123456"})
    assert (early.status_code, early.json()["detail"]) == (400, "MFA is not configured for this account")
    setup = await admin.request("POST", "/auth/mfa/setup")
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/AI-Interview-Tutor:robin@example.com?secret=")
    assert (await admin.request("GET", "/user/me/")).status_code == 401
    assert (await admin.refresh()).status_code == 401

    code = calculate_code(secret, int(time.time()) // STEP_SECONDS)
    assert (await admin.try_log_in()).status_code == 401
    assert (await admin.try_log_in(totp_code="invalid")).status_code == 401
    await admin.log_in(totp_code=code)
    assert (await admin.request("POST", "/auth/mfa/verify", json={"code": code})).json() == {"verified": True}
    wrong = await admin.request("POST", "/auth/mfa/verify", json={"code": "letters"})
    assert (wrong.status_code, wrong.json()["detail"]) == (401, "Invalid MFA code")
    again = await admin.request("POST", "/auth/mfa/setup")
    assert (again.status_code, again.json()["detail"]) == (409, "MFA is already configured")
    assert [row[:3] for row in await identity.audit()] == [("user.mfa_enabled", admin.user_id, admin.user_id)]
