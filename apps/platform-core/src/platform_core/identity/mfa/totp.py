"""Time-based one-time passwords from RFC 6238: SHA-1, 30 seconds, 6 digits."""

import base64
import hashlib
import hmac
import secrets
import struct
import time

STEP_SECONDS = 30
# One step before and after the current one is accepted, because clocks differ.
WINDOW = 1


def generate_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def calculate_code(secret: str, counter: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    number: int = struct.unpack(">I", digest[start : start + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def is_code_valid(secret: str, code: str) -> bool:
    code = code.strip().replace(" ", "")
    if not (code.isascii() and code.isdigit() and len(code) == 6):
        return False
    now = int(time.time()) // STEP_SECONDS
    return any(hmac.compare_digest(calculate_code(secret, now + offset), code) for offset in range(-WINDOW, WINDOW + 1))
