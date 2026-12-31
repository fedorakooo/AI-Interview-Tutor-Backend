from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from platform_core.platform.background import BackgroundTask
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.http.errors import ErrorTable
from platform_core.platform.messaging.consumer import Subscription


class ExtensionError(Exception):
    """An extension from the configuration cannot be used, so Core does not start."""


def _refuse_service_access() -> SqlAlchemyUnitOfWork:
    raise ExtensionError("Core has given no access to the rows of all workspaces")


@dataclass(frozen=True)
class ExtensionContext:
    """What Core gives to an extension. Everything else comes from the public.py files of the modules.

    ``services`` maps an interface from such a file to the implementation that Core has wired.

    ``unit_of_work`` is for the requests: a protected table looks empty until ``require_access`` or
    ``enter_workspace``. ``service_unit_of_work`` sees all workspaces and is only for background work. The handlers of
    the subscriptions get such a unit of work already.
    """

    unit_of_work: Callable[[], SqlAlchemyUnitOfWork]
    services: Mapping[type[Any], object] = field(default_factory=dict)
    service_unit_of_work: Callable[[], SqlAlchemyUnitOfWork] = _refuse_service_access

    def service[T](self, interface: type[T]) -> T:
        implementation = self.services.get(interface)
        if not isinstance(implementation, interface):
            raise ExtensionError(f"Core has no service {interface.__name__}")
        return implementation


@dataclass(frozen=True)
class Registration:
    """What an extension adds to Core. ``dependencies`` maps an interface of Core to its implementation.

    ``steps`` implement ``IWorkspaceStep`` or ``IAccountDeletionStep``. Several extensions can have steps of one
    interface, and all of them run after the steps of Core. ``background_tasks`` start and stop together with Core.
    """

    routers: Sequence[APIRouter] = ()
    subscriptions: Sequence[Subscription] = ()
    errors: ErrorTable = field(default_factory=dict)
    dependencies: Mapping[type[Any], object] = field(default_factory=dict)
    steps: Sequence[object] = ()
    background_tasks: Sequence[BackgroundTask] = ()


@dataclass(frozen=True)
class Extension:
    """An external package that Core loads. The package keeps it in a variable named ``extension``.

    ``name`` is also the branch label of the migrations. ``migrations`` is the folder with the revision files.
    """

    name: str
    register: Callable[[ExtensionContext], Registration]
    migrations: Path | None = None


def load_extensions(packages: Iterable[str]) -> list[Extension]:
    extensions = [_load(package) for package in packages]
    if repeated := _find_repeated(item.name for item in extensions):
        raise ExtensionError(f"Extensions loaded twice: {repeated}")
    return extensions


def _load(package: str) -> Extension:
    try:
        module = import_module(package)
    except ModuleNotFoundError as error:
        # A package that exists but lacks its own dependency must not be reported as missing.
        if error.name is None or not f"{package}.".startswith(f"{error.name}."):
            raise
        raise ExtensionError(f"Extension package {package} is not installed") from error
    extension = getattr(module, "extension", None)
    if not isinstance(extension, Extension):
        raise ExtensionError(f"Package {package} has no variable 'extension' of type Extension")
    return extension


def merge_dependencies(registrations: Iterable[Registration]) -> dict[type[Any], object]:
    """Join the implementations of all extensions. An interface may have only one."""
    merged: dict[type[Any], object] = {}
    for registration in registrations:
        for interface, implementation in registration.dependencies.items():
            if interface in merged:
                raise ExtensionError(f"{interface.__name__} is implemented twice")
            if not isinstance(implementation, interface):
                raise ExtensionError(f"{type(implementation).__name__} does not implement {interface.__name__}")
            merged[interface] = implementation
    return merged


def check_steps(steps: Iterable[object], interfaces: tuple[type[Any], ...]) -> None:
    """A step that Core never calls would be a silent mistake."""
    for step in steps:
        if not isinstance(step, interfaces):
            raise ExtensionError(f"Core has no use for the step {type(step).__name__}")


def check_queues(subscriptions: Iterable[Subscription]) -> None:
    """Two subscriptions with one queue would divide its events between them."""
    if repeated := _find_repeated(item.queue for item in subscriptions):
        raise ExtensionError(f"Queues with several subscriptions: {repeated}")


def _find_repeated(names: Iterable[str]) -> list[str]:
    return sorted(name for name, count in Counter(names).items() if count > 1)
