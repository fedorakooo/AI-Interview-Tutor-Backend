import asyncio
import re
import time
from copy import copy
from urllib.parse import urlparse

import pytest

from platform_core.identity import redis_stores
from platform_core.identity.mfa.totp import STEP_SECONDS, calculate_code
from tests.integration_tests.identity.conftest import NEW_PASSWORD, PASSWORD, Identity, Session

START = "/auth/mfa/replacement/setup"
CONFIRM = "/auth/mfa/replacement/verify"


async def recovered_admin(identity: Identity) -> tuple[Session, str, list[str]]:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    setup = await admin.request("POST", "/auth/mfa/setup")
    secret = setup.json()["secret"]
    code = calculate_code(secret, int(time.time()) // STEP_SECONDS)
    verified = await admin.request("POST", "/auth/mfa/verify", json={"code": code})
    codes = verified.json()["recovery_codes"]
    await admin.log_in(recovery_code=codes[0])
    return admin, secret, codes


async def test_replacement_is_bound_to_recovery_login_and_commits_once(identity: Identity) -> None:
    admin, old, codes = await recovered_admin(identity)
    other = copy(admin)
    await other.log_in(totp_code=calculate_code(old, int(time.time()) // STEP_SECONDS))
    assert (await other.request("POST", START)).status_code == 403
    assert (await admin.request("POST", CONFIRM, json={"code": "123456"})).status_code == 400
    setup = await admin.request("POST", START)
    assert setup.headers.get("cache-control") == "no-store"
    secret = setup.json()["secret"]
    assert secret != old
    body = {"code": calculate_code(secret, int(time.time()) // STEP_SECONDS)}
    assert (await other.request("POST", CONFIRM, json=body)).status_code == 403
    assert (await admin.request("POST", CONFIRM, json={"code": "letters"})).status_code == 401
    assert (await admin.try_log_in()).status_code == 401
    await other.log_in(totp_code=calculate_code(old, int(time.time()) // STEP_SECONDS))
    results = await asyncio.gather(*(admin.request("POST", CONFIRM, json=body) for _ in range(2)))
    assert sorted(result.status_code for result in results) == [200, 401]
    success = next(result for result in results if result.status_code == 200)
    assert success.headers.get("cache-control") == "no-store"
    fresh = success.json()["recovery_codes"]
    assert len(set(fresh)) == 10 and not set(fresh).intersection(codes)
    for session in (admin, other):
        assert (await session.request("GET", "/user/me/")).status_code == 401
        assert (await session.refresh()).status_code == 401
    assert (await admin.try_log_in(recovery_code=codes[1])).status_code == 401
    await admin.log_in(totp_code=body["code"])
    await admin.log_in(recovery_code=fresh[0])
    assert [row.action for row in await identity.audit()].count("user.mfa_replaced") == 1


async def test_only_the_latest_original_recovery_token_can_replace_the_device(identity: Identity) -> None:
    admin, _, codes = await recovered_admin(identity)
    assert (await admin.request("POST", START)).status_code == 200
    refreshed = copy(admin)
    refreshed.access_token = (await admin.refresh()).json()["access_token"]
    assert (await refreshed.request("POST", START)).status_code == 403
    latest = copy(admin)
    await latest.log_in(recovery_code=codes[1])
    assert (await admin.request("POST", START)).status_code == 403
    assert (await latest.request("POST", CONFIRM, json={"code": "123456"})).status_code == 400
    assert (await latest.request("POST", START)).status_code == 200


async def test_rotation_revokes_pending_replacement(identity: Identity) -> None:
    admin, old, _ = await recovered_admin(identity)
    setup = await admin.request("POST", START)
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    body = {"code": calculate_code(old, int(time.time()) // STEP_SECONDS)}
    assert (await admin.request("POST", "/auth/mfa/recovery-codes", json=body)).status_code == 200
    assert (await admin.request("POST", CONFIRM, json={"code": code})).status_code == 403
    assert (await admin.request("POST", START)).status_code == 403


async def test_replacement_permission_expires(identity: Identity, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redis_stores, "MFA_SETUP_TTL_SECONDS", 1)
    admin, old, _ = await recovered_admin(identity)
    assert (await admin.request("POST", START)).status_code == 200
    await asyncio.sleep(1.1)
    assert (await admin.request("POST", START)).status_code == 403
    await admin.log_in(totp_code=calculate_code(old, int(time.time()) // STEP_SECONDS))


async def test_only_confirming_the_first_code_activates_mfa_and_ends_old_sessions(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    early = await admin.request("POST", "/auth/mfa/verify", json={"code": "123456"})
    assert (early.status_code, early.json()["detail"]) == (400, "MFA is not configured for this account")
    setup = await admin.request("POST", "/auth/mfa/setup")
    assert setup.status_code == 200
    assert setup.headers.get("cache-control") == "no-store"
    secret = setup.json()["secret"]
    assert urlparse(setup.json()["otpauth_uri"]).path == "/AI-Interview-Tutor:robin%40example.com"
    wrong = await admin.request("POST", "/auth/mfa/verify", json={"code": "letters"})
    assert (wrong.status_code, wrong.json()["detail"]) == (401, "Invalid MFA code")
    assert (await admin.request("GET", "/user/me/")).status_code == 200
    assert (await admin.refresh()).status_code == 200
    await admin.log_in()
    assert await identity.audit() == []

    code = calculate_code(secret, int(time.time()) // STEP_SECONDS)
    verified = await admin.request("POST", "/auth/mfa/verify", json={"code": code})
    assert verified.headers.get("cache-control") == "no-store"
    assert verified.json()["verified"] is True
    codes = verified.json()["recovery_codes"]
    assert len(set(codes)) == len(codes) == 10
    assert all(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{8}){3}", item) for item in codes)
    assert (await admin.request("GET", "/user/me/")).status_code == 401
    assert (await admin.refresh()).status_code == 401

    assert (await admin.try_log_in()).status_code == 401
    assert (await admin.try_log_in(totp_code="invalid")).status_code == 401
    await admin.log_in(totp_code=code)
    assert (await admin.request("POST", "/auth/mfa/verify", json={"code": code})).json() == {"verified": True}
    wrong = await admin.request("POST", "/auth/mfa/verify", json={"code": "letters"})
    assert (wrong.status_code, wrong.json()["detail"]) == (401, "Invalid MFA code")
    again = await admin.request("POST", "/auth/mfa/setup")
    assert (again.status_code, again.json()["detail"]) == (409, "MFA is already configured")
    assert [row[:3] for row in await identity.audit()] == [("user.mfa_enabled", admin.user_id, admin.user_id)]


async def test_an_interrupted_setup_can_be_restarted(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    assert (await admin.request("POST", "/auth/mfa/setup")).status_code == 200
    await admin.log_in()
    setup = await admin.request("POST", "/auth/mfa/setup")
    assert setup.status_code == 200
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    assert (await admin.request("POST", "/auth/mfa/verify", json={"code": code})).status_code == 200
    await admin.log_in(totp_code=code)


async def test_recovery_requires_the_password_and_consumes_one_code_once(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    setup = await admin.request("POST", "/auth/mfa/setup")
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    verified = await admin.request("POST", "/auth/mfa/verify", json={"code": code})
    recovery = verified.json()["recovery_codes"][0]
    assert (await admin.try_log_in("wrong", recovery_code=recovery)).status_code == 401
    assert (await admin.try_log_in(totp_code=code, recovery_code=recovery)).status_code == 401
    other = await identity.sign_up("other", role="PLATFORM_ADMIN")
    other_setup = await other.request("POST", "/auth/mfa/setup")
    other_code = calculate_code(other_setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    assert (await other.request("POST", "/auth/mfa/verify", json={"code": other_code})).status_code == 200
    assert (await other.try_log_in(recovery_code=recovery)).status_code == 401
    attempts = await asyncio.gather(*(admin.try_log_in(recovery_code=recovery) for _ in range(2)))
    assert sorted(item.status_code for item in attempts) == [200, 401]
    assert (await admin.try_log_in(recovery_code=recovery)).status_code == 401
    assert (await admin.try_log_in()).status_code == 401
    await admin.log_in(totp_code=code)
    assert [row.action for row in await identity.audit()].count("user.mfa_recovery_code_used") == 1


async def test_rotating_recovery_codes_requires_the_authenticator_and_invalidates_the_old_set(
    identity: Identity,
) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    path = "/auth/mfa/recovery-codes"
    assert (await admin.request("POST", path, json={"code": "000000"})).status_code == 400
    setup = await admin.request("POST", "/auth/mfa/setup")
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    verified = await admin.request("POST", "/auth/mfa/verify", json={"code": code})
    previous = verified.json()["recovery_codes"]
    await admin.log_in(totp_code=code)
    assert (await admin.request("POST", path, json={"code": "letters"})).status_code == 401
    assert (await admin.try_log_in(recovery_code=previous[0])).status_code == 200
    rotated = await admin.request("POST", path, json={"code": code})
    assert rotated.status_code == 200
    assert rotated.headers.get("cache-control") == "no-store"
    assert (await admin.try_log_in(recovery_code=previous[1])).status_code == 401
    await admin.log_in(recovery_code=rotated.json()["recovery_codes"][0])


async def test_a_pending_setup_is_bound_to_the_account_and_auth_version(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    other = await identity.sign_up("alex", role="PLATFORM_ADMIN")
    setup = await admin.request("POST", "/auth/mfa/setup")
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    assert (await other.request("POST", "/auth/mfa/verify", json={"code": code})).status_code == 400
    change = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    assert (await admin.request("POST", "/auth/change-password", json=change)).status_code == 200
    await admin.log_in(NEW_PASSWORD)
    assert (await admin.request("POST", "/auth/mfa/verify", json={"code": code})).status_code == 400


async def test_expired_setup_leaves_password_login_available(
    identity: Identity, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(redis_stores, "MFA_SETUP_TTL_SECONDS", 1)
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    setup = await admin.request("POST", "/auth/mfa/setup")
    await asyncio.sleep(1.1)
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    assert (await admin.request("POST", "/auth/mfa/verify", json={"code": code})).status_code == 400
    await admin.log_in()


async def test_concurrent_confirmations_enable_mfa_once(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    setup = await admin.request("POST", "/auth/mfa/setup")
    code = calculate_code(setup.json()["secret"], int(time.time()) // STEP_SECONDS)
    responses = await asyncio.gather(
        *(admin.request("POST", "/auth/mfa/verify", json={"code": code}) for _ in range(2))
    )
    assert sorted(response.status_code for response in responses) == [200, 401]
    assert [row[0] for row in await identity.audit()] == ["user.mfa_enabled"]
