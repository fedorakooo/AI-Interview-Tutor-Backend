from shared_models.messaging.retry_policy import get_retry_count


class TestGetRetryCount:
    def test_returns_zero_for_missing_headers(self) -> None:
        assert get_retry_count(None) == 0

    def test_returns_zero_for_missing_key(self) -> None:
        assert get_retry_count({}) == 0

    def test_parses_integer_header(self) -> None:
        assert get_retry_count({"x-retry-count": 2}) == 2

    def test_parses_string_header(self) -> None:
        assert get_retry_count({"x-retry-count": "1"}) == 1

    def test_returns_zero_for_invalid_header(self) -> None:
        assert get_retry_count({"x-retry-count": "invalid"}) == 0
