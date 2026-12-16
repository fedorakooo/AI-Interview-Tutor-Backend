"""The way of a CV through the real broker: the task to the worker and the result back."""

import asyncio
import json
import os
import sys
from datetime import timedelta

import pytest
from aio_pika.exceptions import ChannelPreconditionFailed

from platform_core.candidate_profile.analysis.overdue import RepeatOverdueAnalyses
from platform_core.candidate_profile.documents.use_cases import AnalysisRequests
from platform_core.config import Settings
from platform_core.platform.messaging.broker import BrokerConnection
from tests.integration_tests.candidate_profile.conftest import Cvs, completed, failed
from tests.integration_tests.candidate_profile.crashing_upload import CRASH_EXIT_CODE
from tests.integration_tests.messaging.conftest import wait_until
from tests.integration_tests.tcp_proxy import TcpProxy

SEVEN_DAYS_MS = int(timedelta(days=7).total_seconds() * 1000)


async def take_task(cvs: Cvs) -> dict[str, str]:
    """Wait for the task that the worker would get."""
    queue = await cvs.channel.get_queue(cvs.settings.rabbitmq.cv_analyzer_queue_name)
    async with asyncio.timeout(20):
        while (message := await queue.get(no_ack=True, fail=False)) is None:
            await asyncio.sleep(0.05)
    task: dict[str, str] = json.loads(message.body)
    return task


async def test_task_survives_a_stopped_broker(settings: Settings, cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    proxy = TcpProxy(settings.rabbitmq.host, settings.rabbitmq.port)
    await proxy.start()
    await proxy.stop()
    settings.rabbitmq.host, settings.rabbitmq.port = "127.0.0.1", proxy.port
    await cvs.start()

    cv = await cvs.add(await cvs.personal(robin), robin)
    await asyncio.sleep(1.5)
    [row] = await cvs.query("SELECT published_at FROM outbox_messages WHERE message_type = 'CVAnalysisJobMessage'")
    assert row.published_at is None

    async with proxy:
        assert (await take_task(cvs))["correlation_id"] == cv["correlation_id"]
        await cvs.running.aclose()


async def test_task_survives_a_crash_between_the_commit_and_the_publication(settings: Settings, cvs: Cvs) -> None:
    robin = await cvs.person("robin")
    environment = {
        **os.environ,
        "S3_BUCKET_NAME": settings.s3.bucket_name,
        "RABBITMQ_CV_ANALYZER_QUEUE_NAME": settings.rabbitmq.cv_analyzer_queue_name,
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.integration_tests.candidate_profile.crashing_upload",
        str(robin.user_id),
        env=environment,
    )
    assert await process.wait() == CRASH_EXIT_CODE
    status = await cvs.old_status(robin)
    assert status["status"] == "pending"

    await cvs.start()
    assert (await take_task(cvs))["correlation_id"] == status["correlation_id"]


async def test_result_is_stored_once_and_a_later_message_does_not_change_it(cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    cv = await cvs.add(workspace_id, robin)
    await cvs.start()
    await cvs.wait_for_marker()

    result = completed(cv["correlation_id"])
    await cvs.publish(result)

    async def is_completed() -> bool:
        return (await cvs.get(workspace_id, cv, robin))["status"] == "completed"

    await wait_until(is_completed)
    stored = await cvs.get(workspace_id, cv, robin)
    assert stored["data"] == result.payload.cv.model_dump(mode="json")
    [before] = await cvs.query("SELECT *, xmin FROM cv_documents WHERE user_id = :id", id=robin.user_id)

    await cvs.publish(result)
    await cvs.publish(completed(cv["correlation_id"], "Designer"))
    await cvs.publish(failed(cv["correlation_id"]))
    await cvs.wait_for_marker()
    # xmin is the transaction of the last write, so not even the same values were written again.
    assert await cvs.query("SELECT *, xmin FROM cv_documents WHERE user_id = :id", id=robin.user_id) == [before]


async def test_failure_is_shown_and_a_later_success_replaces_it(cvs: Cvs) -> None:
    robin = await cvs.person("robin")
    cv = await cvs.add_old(robin)
    await cvs.start()
    await cvs.wait_for_marker()

    async def has_status(status: str) -> bool:
        return (await cvs.old_status(robin))["status"] == status

    await cvs.publish(failed(cv))
    await wait_until(lambda: has_status("failed"))
    shown = await cvs.old_status(robin)
    assert shown["error_code"] == "INVALID_PDF"
    assert "damaged" in shown["error_message"]

    await cvs.publish(completed(cv))
    await wait_until(lambda: has_status("completed"))
    assert (await cvs.old_status(robin))["error_code"] is None


async def test_result_of_an_unknown_cv_is_not_stored(cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    cv = await cvs.add(workspace_id, robin)
    assert (await robin.request("DELETE", f"/workspaces/{workspace_id}/cvs/{cv['id']}")).status_code == 204
    await cvs.start()
    await cvs.publish(completed(cv["correlation_id"]))
    await cvs.wait_for_marker()
    assert await cvs.query("SELECT 1 FROM cv_documents WHERE user_id = :id", id=robin.user_id) == []
    assert await cvs.query("SELECT 1 FROM legacy_cv_results") == []


async def test_malformed_message_goes_to_the_dead_letters_and_the_consumer_goes_on(
    cvs: Cvs, caplog: pytest.LogCaptureFixture
) -> None:
    await cvs.start()
    await cvs.send(b'{"event_type": "cv_analysis.completed", "payload": {"cv": {"user_name": "Secret Person"}}}')
    await cvs.wait_for_marker()
    dead_letters = await cvs.channel.get_queue(f"{cvs.settings.rabbitmq.cv_results_queue_name}.dlq")
    message = await dead_letters.get(no_ack=True)
    assert message is not None and message.headers["x-dead-letter-reason"] == "invalid_format"
    assert "Secret Person" not in caplog.text


async def test_results_expire_after_seven_days_in_both_queues(settings: Settings, cvs: Cvs) -> None:
    """The broker refuses to declare a queue again with another lifetime of its messages."""
    await cvs.start()
    await cvs.wait_for_marker()
    broker = BrokerConnection(settings.rabbitmq)
    connection = await broker.get()
    for name in (settings.rabbitmq.cv_results_queue_name, f"{settings.rabbitmq.cv_results_queue_name}.dlq"):
        channel = await connection.channel()
        await channel.declare_queue(name, durable=True, arguments={"x-message-ttl": SEVEN_DAYS_MS})
        with pytest.raises(ChannelPreconditionFailed):
            await channel.declare_queue(name, durable=True, arguments={"x-message-ttl": SEVEN_DAYS_MS + 1})
    await broker.close()


async def test_overdue_analysis_is_repeated_twice_and_then_given_up(cvs: Cvs) -> None:
    robin, boris = await cvs.person("robin"), await cvs.person("boris")
    overdue, fresh = await cvs.add_old(robin), await cvs.add_old(boris)
    repeat = RepeatOverdueAnalyses(cvs.unit_of_work, AnalysisRequests(cvs.settings.rabbitmq.cv_analyzer_queue_name))

    async def pass_time(minutes: int) -> None:
        await cvs.query(
            "UPDATE cv_documents SET analysis_requested_at = analysis_requested_at - make_interval(mins => :minutes)"
            " WHERE user_id = :id",
            minutes=minutes,
            id=robin.user_id,
        )

    async def count_tasks() -> int:
        return [task["correlation_id"] for task in await cvs.tasks()].count(overdue)

    await pass_time(14)
    await repeat()
    assert await count_tasks() == 1
    for expected in (2, 3):
        await pass_time(16)
        await repeat()
        await repeat()
        assert await count_tasks() == expected
    assert (await cvs.old_status(robin))["status"] == "pending"

    await pass_time(16)
    await repeat()
    assert await count_tasks() == 3
    shown = await cvs.old_status(robin)
    assert (shown["status"], shown["error_code"]) == ("failed", "ANALYSIS_TIMEOUT")
    assert (await cvs.old_status(boris))["correlation_id"] == fresh
    assert (await cvs.old_status(boris))["status"] == "pending"
