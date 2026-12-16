import base64

import pytest

from platform_core.identity.mfa import totp

# The test vectors of RFC 6238, appendix B, cut to six digits.
SECRET = base64.b32encode(b"12345678901234567890").decode()


@pytest.mark.parametrize(("now", "code"), [(59, "287082"), (1111111109, "081804"), (20000000000, "353130")])
def test_codes_match_the_standard(now: int, code: str) -> None:
    assert totp.calculate_code(SECRET, now // totp.STEP_SECONDS) == code


@pytest.mark.parametrize(("shift", "is_valid"), [(-60, False), (-30, True), (0, True), (30, True), (60, False)])
def test_neighbouring_codes_are_accepted(monkeypatch: pytest.MonkeyPatch, shift: int, is_valid: bool) -> None:
    monkeypatch.setattr(totp.time, "time", lambda: 1111111109 + shift)
    assert totp.is_code_valid(SECRET, "081 804") is is_valid


@pytest.mark.parametrize("code", ["", "12345", "1234567", "letter", "٠٨١٨٠٤"])
def test_other_text_is_not_a_code(code: str) -> None:
    assert not totp.is_code_valid(SECRET, code)
