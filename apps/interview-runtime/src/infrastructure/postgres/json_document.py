from typing import Any


# JSONB cannot store the zero character. One character takes its place, so the spans of quotes stay valid.
def replace_zero_characters(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd")
    if isinstance(value, dict):
        return {key: replace_zero_characters(item) for key, item in value.items()}
    if isinstance(value, list):
        return [replace_zero_characters(item) for item in value]
    return value
