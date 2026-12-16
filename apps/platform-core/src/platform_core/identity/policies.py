"""Rules for the data that a user enters."""

import re
from typing import Annotated

from pydantic import AfterValidator, SecretStr

# bcrypt ignores everything after this byte, so a longer password would give a false sense of strength.
BCRYPT_MAX_BYTES = 72


def check_name(value: str) -> str:
    value = value.strip()
    if not 3 <= len(value) <= 30:
        raise ValueError("Name must be between 3 and 30 characters")
    if not re.match(r"^[a-zA-Zа-яА-ЯёЁ\-\'\s]+$", value):
        raise ValueError("Name contains invalid characters.")
    return value


def check_username(value: str) -> str:
    value = value.strip()
    if not 4 <= len(value) <= 30:
        raise ValueError("Username must be between 4 and 30 characters")
    if not re.match(r"^[a-zA-Z0-9_\.]+$", value):
        raise ValueError("Username can only contain letters, digits, underscores, and dots")
    if value[0] in "._" or value[-1] in "._":
        raise ValueError("Username cannot start or end with '.' or '_'")
    if re.search(r"[._]{2,}", value):
        raise ValueError("Username cannot contain consecutive '.' or '_'")
    return value


def check_phone_number(value: str) -> str:
    value = re.sub(r"[^\d+]", "", value)
    if len(value) < 10:
        raise ValueError("Invalid phone number format")
    if not re.match(r"^\+?\d{10,15}$", value):
        raise ValueError("Must be 10-15 digits with optional '+' prefix")
    return value


def check_password(value: SecretStr) -> SecretStr:
    password = value.get_secret_value()
    if not 8 <= len(password) <= 128:
        raise ValueError("Password must be between 8 and 128 characters")
    if len(password.encode()) > BCRYPT_MAX_BYTES:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    if not re.search(r"\d", password):
        raise ValueError("Password must contain at least one digit")
    return value


Name = Annotated[str, AfterValidator(check_name)]
Username = Annotated[str, AfterValidator(check_username)]
PhoneNumber = Annotated[str, AfterValidator(check_phone_number)]
NewPassword = Annotated[SecretStr, AfterValidator(check_password)]
