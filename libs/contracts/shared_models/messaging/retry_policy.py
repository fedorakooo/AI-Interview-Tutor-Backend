from typing import Any

MAX_RETRIES = 3
RETRY_HEADER = "x-retry-count"
DLQ_REASON_HEADER = "x-dead-letter-reason"
DLQ_ORIGINAL_QUEUE_HEADER = "x-original-queue"
DLQ_ALERT_MARKER = "DLQ_ALERT"


def get_retry_count(headers: dict[str, Any] | None) -> int:
    if not headers:
        return 0

    raw_count = headers.get(RETRY_HEADER, 0)
    try:
        return int(raw_count)
    except (TypeError, ValueError):
        return 0
