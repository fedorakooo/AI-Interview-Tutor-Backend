"""RabbitMQ deletes the messages that can lead to a person after 7 days, also in the queues of an older version."""

import os

import httpx
import pytest
from api_client import wait_until

WEEK_MS = 7 * 24 * 60 * 60 * 1000
TASK_QUEUES = {
    os.environ[f"RABBITMQ_{name}_QUEUE_NAME"]
    for name in ("SEND_EMAIL", "CV_ANALYZER", "REPORT_WRITER", "TEXT_WRITER", "QUIZ_WRITER", "QUIZ_CHECKER")
}


@pytest.fixture
def broker() -> httpx.Client:
    auth = (os.environ["RABBITMQ_USER"], os.environ["RABBITMQ_PASSWORD"])
    return httpx.Client(base_url="http://rabbitmq:15672/api", auth=auth, timeout=30, trust_env=False)


def read_policies(broker: httpx.Client) -> dict[str, dict[str, int]]:
    """Map every queue to the definition of its policy."""
    response = broker.get("/queues")
    assert response.status_code == 200
    return {queue["name"]: queue.get("effective_policy_definition") or {} for queue in response.json()}


def test_queues_with_personal_data_have_a_lifetime(broker: httpx.Client) -> None:
    with broker:
        wait_until(lambda: read_policies(broker).keys() >= TASK_QUEUES, description="the task queues", timeout=30)
        policies = read_policies(broker)
    limited = {name for name in policies if name in TASK_QUEUES or name.endswith(".dlq")}
    assert len(limited) > len(TASK_QUEUES)
    assert {name: policies[name] for name in limited} == dict.fromkeys(limited, {"message-ttl": WEEK_MS})
    # An event is never sent again, and a retry queue has its own short delay.
    assert not [name for name in policies.keys() - limited if policies[name]]
