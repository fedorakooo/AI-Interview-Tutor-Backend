from api_client import PLATFORM_CORE_URL, ApiClient


def test_core_reaches_every_dependency(api: ApiClient) -> None:
    assert api.call("GET", f"{PLATFORM_CORE_URL}/health/ready") == {
        "status": "ok",
        "checks": {"postgres": "ok", "redis": "ok", "rabbitmq": "ok"},
    }


def test_core_answers_errors_in_one_format(api: ApiClient) -> None:
    assert api.call("GET", f"{PLATFORM_CORE_URL}/missing", expect=404) == {
        "code": "NOT_FOUND",
        "detail": "Not Found",
        "error_code": "NOT_FOUND",
    }
