from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from shared_models.messaging.text_events import TextTaskInput

from platform_core.config import Settings
from platform_core.main import create_app
from platform_core.public import Extension, Registration
from platform_core.text_tasks.public import ITextTaskSource

TOKEN = "text-token"
TASK = TextTaskInput(
    task_id=uuid4(), workspace_id=uuid4(), prompt_version="text-1", instructions="Write.", data='{"a": 1}'
)


class PaidTexts(ITextTaskSource):
    async def get_input(self, task_id: UUID) -> TextTaskInput | None:
        return TASK if task_id == TASK.task_id else None


async def ask(settings: Settings, task_id: UUID, token: str | None = TOKEN) -> httpx.Response:
    settings = settings.model_copy(update={"internal_service_token": SecretStr(TOKEN)})
    transport = httpx.ASGITransport(app=create_app(settings))
    headers = {"X-Internal-Service-Token": token} if token else {}
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as client:
        return await client.get(f"/api/internal/text-tasks/{task_id}", headers=headers)


async def test_open_core_has_no_text_tasks(settings: Settings) -> None:
    assert (await ask(settings, TASK.task_id)).status_code == 404


async def test_worker_reads_the_task_of_an_extension(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    registration = Registration(dependencies={ITextTaskSource: PaidTexts()})
    monkeypatch.setattr("platform_core.main.load_extensions", lambda _: [Extension("paid", lambda _: registration)])

    answer = await ask(settings, TASK.task_id)

    assert (answer.status_code, TextTaskInput.model_validate_json(answer.content)) == (200, TASK)
    assert (await ask(settings, uuid4())).status_code == 404
    assert (await ask(settings, TASK.task_id, token=None)).status_code == 401
    assert (await ask(settings, TASK.task_id, token="wrong")).status_code == 401
