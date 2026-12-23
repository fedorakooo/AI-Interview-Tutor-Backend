import sys
from abc import ABC, abstractmethod
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import UUID

import httpx
import pytest
from alembic.config import Config
from fastapi import APIRouter

from platform_core import container as container_module
from platform_core.assessment.public import IPersonalWords
from platform_core.billing.public import IInterviewUsage
from platform_core.config import Settings
from platform_core.container import build_container
from platform_core.identity.public import IAccountDeletionStep
from platform_core.main import create_app
from platform_core.migrate import add_extension_migrations
from platform_core.notifications.public import IWorkspaceEmails
from platform_core.platform.extensions import ExtensionError
from platform_core.platform.http.errors import ErrorResponse
from platform_core.platform.messaging.consumer import Subscription
from platform_core.public import BackgroundTask, Extension, ExtensionContext, Registration, SqlAlchemyUnitOfWork
from platform_core.text_tasks.public import ITextTasks
from platform_core.training.public import IInterviewSessions
from platform_core.workspaces.account_steps import DeletePersonalWorkspace

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


class IGreeting(ABC):
    @abstractmethod
    def text(self) -> str: ...


class CoreGreeting(IGreeting):
    def text(self) -> str:
        return "core"


class PaidGreeting(IGreeting):
    def text(self) -> str:
        return "paid"


class PaidError(Exception): ...


def install(monkeypatch: pytest.MonkeyPatch, name: str, registration: Registration | None) -> str:
    """Add an importable package, as an installed wheel would."""
    module = ModuleType(name)
    if registration is not None:
        vars(module)["extension"] = Extension(name, lambda context: registration)
    monkeypatch.setitem(sys.modules, name, module)
    return name


def with_extensions(settings: Settings, *names: str) -> Settings:
    return settings.model_copy(update={"extensions": list(names)})


def test_extensions_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().extensions == []
    monkeypatch.setenv("EXTENSIONS", '["paid_one", "paid_two"]')
    assert Settings().extensions == ["paid_one", "paid_two"]


async def test_extension_adds_routes_and_errors(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    router = APIRouter()

    @router.get("/paid")
    async def paid(fail: bool = False) -> str:
        if fail:
            raise PaidError("No plan")
        return "paid"

    name = install(monkeypatch, "paid_one", Registration([router], errors={PaidError: ErrorResponse(402, "NO_PLAN")}))
    transport = httpx.ASGITransport(app=create_app(with_extensions(settings, name)))
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as client:
        assert (await client.get("/paid")).json() == "paid"
        failed = await client.get("/paid", params={"fail": True})
        assert (failed.status_code, failed.json()["code"]) == (402, "NO_PLAN")
        assert (await client.get("/health")).status_code == 200


async def test_core_without_extensions_has_no_paid_routes(settings: Settings) -> None:
    transport = httpx.ASGITransport(app=create_app(settings))
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as client:
        assert (await client.get("/paid")).status_code == 404


def test_extension_replaces_a_dependency_of_core(settings: Settings) -> None:
    def build(registration: Registration) -> IGreeting:
        container = build_container(settings, extensions=[Extension("paid", lambda context: registration)])
        return container.dependency(IGreeting, CoreGreeting())  # type: ignore[type-abstract]

    assert build(Registration()).text() == "core"
    assert build(Registration(dependencies={IGreeting: PaidGreeting()})).text() == "paid"


def test_extension_subscribes_next_to_core(settings: Settings) -> None:
    contexts: list[ExtensionContext] = []

    def register(context: ExtensionContext) -> Registration:
        contexts.append(context)
        return Registration(subscriptions=[Subscription("paid.queue", ())])

    container = build_container(settings, [Subscription("core.queue", ())], [Extension("paid", register)])
    assert [item.queue for item in container.subscriptions] == [
        "platform-core.cv-results",
        "platform-core.notifications",
        "platform-core.interview-events",
        "platform-core.finished-interviews",
        "platform-core.report-results",
        "platform-core.source-matches",
        "platform-core.knowledge-profiles",
        "core.queue",
        "paid.queue",
    ]
    assert contexts[0].unit_of_work() is not contexts[0].unit_of_work()


def test_extension_gets_the_services_of_core(settings: Settings) -> None:
    contexts: list[ExtensionContext] = []

    def register(context: ExtensionContext) -> Registration:
        contexts.append(context)
        return Registration()

    container = build_container(settings, extensions=[Extension("paid", register)])

    sessions = contexts[0].service(IInterviewSessions)  # type: ignore[type-abstract]
    assert sessions is container.training.sessions
    usage = contexts[0].service(IInterviewUsage)  # type: ignore[type-abstract]
    assert usage is container.billing.interview_usage
    emails = contexts[0].service(IWorkspaceEmails)  # type: ignore[type-abstract]
    assert emails is container.notifications.workspace_emails
    words = contexts[0].service(IPersonalWords)  # type: ignore[type-abstract]
    assert words is container.assessment.personal_words
    assert contexts[0].service(ITextTasks)  # type: ignore[type-abstract]
    with pytest.raises(ExtensionError, match="Core has no service IGreeting"):
        contexts[0].service(IGreeting)  # type: ignore[type-abstract]


class ForgetNotes(IAccountDeletionStep):
    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...


def test_extension_adds_a_step_after_those_of_core(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[Any] = []
    build = container_module.build_identity

    def build_identity(*arguments: Any) -> Any:
        given.extend(arguments[-1])
        return build(*arguments)

    monkeypatch.setattr(container_module, "build_identity", build_identity)
    step = ForgetNotes()
    build_container(settings, extensions=[Extension("paid", lambda context: Registration(steps=[step]))])
    # The personal workspace goes last, when no step needs it any more.
    assert given[-2] is step
    assert isinstance(given[-1], DeletePersonalWorkspace)


def test_extension_adds_a_background_task(settings: Settings) -> None:
    async def work() -> bool:
        return False

    task = BackgroundTask("paid work", work, interval_seconds=60)
    registration = Registration(background_tasks=[task])
    container = build_container(settings, extensions=[Extension("paid", lambda context: registration)])
    assert container.background_tasks()[-1] is task


@pytest.mark.parametrize(
    ("registrations", "message"),
    [
        ([Registration(dependencies={IGreeting: PaidGreeting()})] * 2, "IGreeting is implemented twice"),
        ([Registration(dependencies={IGreeting: object()})], "object does not implement IGreeting"),
        ([Registration(steps=[PaidGreeting()])], "no use for the step PaidGreeting"),
        ([Registration(subscriptions=[Subscription("same", ())])] * 2, r"several subscriptions: \['same'\]"),
        ([Registration(errors={PaidError: ErrorResponse(402, "NO_PLAN")})] * 2, "mapped twice"),
    ],
)
def test_conflicts_stop_the_start(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, registrations: list[Registration], message: str
) -> None:
    names = [install(monkeypatch, f"paid_{number}", item) for number, item in enumerate(registrations)]
    with pytest.raises(Exception, match=message):
        create_app(with_extensions(settings, *names))


def test_unusable_package_stops_the_start(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(Exception, match="package missing_package is not installed"):
        create_app(with_extensions(settings, "missing_package"))
    with pytest.raises(Exception, match="has no variable 'extension'"):
        create_app(with_extensions(settings, install(monkeypatch, "paid_one", None)))
    name = install(monkeypatch, "paid_two", Registration())
    with pytest.raises(Exception, match="loaded twice"):
        create_app(with_extensions(settings, name, name))


@pytest.mark.parametrize(
    ("down_revision", "label", "message"),
    [
        ("7e09b0c1d2e3", "paid", "continues another history"),
        (None, None, "needs branch_labels"),
        (None, "other", "needs branch_labels"),
    ],
)
def test_migrations_of_an_extension_are_a_separate_branch(
    tmp_path: Path, down_revision: str | None, label: str | None, message: str
) -> None:
    (tmp_path / "1_first.py").write_text(
        f"revision = 'aaa'\ndown_revision = {down_revision!r}\nbranch_labels = {label!r}\n"
        "def upgrade(): ...\ndef downgrade(): ...\n"
    )
    extension = Extension("paid", lambda context: Registration(), tmp_path)
    with pytest.raises(Exception, match=message):
        add_extension_migrations(Config(ALEMBIC_INI), [extension])
