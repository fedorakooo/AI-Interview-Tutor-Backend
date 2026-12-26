"""A name lives in ``contracts`` only while two components need it. A name of one component belongs to its own code."""

import ast
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

from checker import REPOSITORY, Component, find_components, read_imports

CONTRACTS = "contracts"
# Names that one component uses for now, with the reason why they stay.
ALLOWED = {
    f"contracts.messaging.text_events.{name}": "the answer to an extension of Core, which is not in this repository"
    for name in ("GeneratedText", "TextCompleted", "TextCompletedPayload", "TextFailed", "TextFailedPayload")
}

type Definition = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | ast.TypeAlias | ast.Assign | ast.AnnAssign


class Contracts:
    """The public names of the package. A name is known by the module that defines it, for example ``cv.cv_data.CVData``."""

    def __init__(self, component: Component) -> None:
        self.component = component
        self.definitions: dict[str, Definition] = {}
        self._exports: dict[str, dict[str, str]] = {}
        for path in component.files():
            module = component.module_name(path)
            names = self._exports.setdefault(module, {})
            for item in read_imports(path, module, path.name == "__init__.py"):
                if item.alias and component.owns(item.module):
                    names[item.alias] = item.target
            for node in ast.parse(path.read_text(encoding="utf-8")).body:
                for name in _defined_names(node):
                    names[name] = f"{module}.{name}"
                    self.definitions[f"{module}.{name}"] = node  # type: ignore[assignment]

    def resolve(self, target: str) -> str:
        """Follow the re-exports of the packages to the module that defines the name."""
        seen: set[str] = set()
        while target not in self.definitions and target not in seen:
            seen.add(target)
            module, _, name = target.rpartition(".")
            target = self._exports.get(module, {}).get(name, target)
        return target

    def find_used(self, module: str, tree: ast.AST, imported: Mapping[str, str]) -> set[str]:
        """Return the definitions that the code names, directly or as an attribute of an imported module."""
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name | ast.Attribute):
                first, *rest = ast.unparse(node).split(".")
                target = ".".join([imported.get(first, f"{module}.{first}"), *rest])
                if (found := self.resolve(target)) in self.definitions:
                    used.add(found)
        return used

    def find_related(self) -> dict[str, set[str]]:
        """Map every definition to the ones that it is made of."""
        return {
            name: self.find_used(module, node, self._exports[module]) - {name}
            for name, node in self.definitions.items()
            for module in [name.rpartition(".")[0]]
        }


def _defined_names(node: ast.stmt) -> list[str]:
    targets: Iterable[ast.expr] = ()
    match node:
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return [name]
        case ast.TypeAlias(name=ast.Name(id=name)):
            return [name]
        case ast.Assign():
            targets = node.targets
        case ast.AnnAssign():
            targets = [node.target]
    return [item.id for item in targets if isinstance(item, ast.Name) and item.id != "__all__"]


def find_users(repository: Path) -> dict[str, set[str]]:
    """Map every public name of ``contracts`` to the components that need it, also through another contract."""
    components = {item.directory: item for item in find_components(repository)}
    directory = f"libs/{CONTRACTS}"
    components.pop(directory)
    contracts = Contracts(Component(repository, directory, repository / directory / CONTRACTS, CONTRACTS))
    related = contracts.find_related()
    users: dict[str, set[str]] = defaultdict(set)
    for directory, component in components.items():
        for path in component.files():
            module, is_package = component.module_name(path), path.name == "__init__.py"
            imports = [item for item in read_imports(path, module, is_package) if contracts.component.owns(item.module)]
            if not imports:
                continue
            # ``import contracts.cv`` gives the name of the package, and ``import contracts.cv as cv`` gives the module.
            imported = {item.alias.split(".")[0]: item.target for item in imports if item.alias}
            imported |= {CONTRACTS: CONTRACTS} if any(item.alias == item.target for item in imports) else {}
            tree = ast.parse(path.read_text(encoding="utf-8"))
            found = contracts.find_used(module, tree, imported) | {contracts.resolve(item.target) for item in imports}
            queue = [name for name in found if name in contracts.definitions]
            while queue:
                name = queue.pop()
                if directory not in users[name]:
                    users[name].add(directory)
                    queue.extend(related[name])
    return {name: users[name] for name in contracts.definitions if not name.rpartition(".")[2].startswith("_")}


def find_lonely(repository: Path) -> dict[str, set[str]]:
    return {name: users for name, users in find_users(repository).items() if len(users) < 2}


def test_every_contract_is_used_by_two_components() -> None:
    lonely = find_lonely(REPOSITORY)
    assert {name: users for name, users in lonely.items() if name not in ALLOWED} == {}
    assert ALLOWED.keys() <= lonely.keys(), "Remove the names that two components use again"


def test_all_ways_to_import_a_contract_are_understood(tmp_path: Path) -> None:
    files = {
        "libs/contracts/contracts/__init__.py": "",
        "libs/contracts/contracts/events/__init__.py": (
            "from contracts.events.messages import Direct, Exported\n__all__ = ['Direct', 'Exported']\n"
        ),
        "libs/contracts/contracts/events/messages.py": (
            "class Part: ...\nclass Direct:\n    part: Part\nclass Exported: ...\nclass ByModule: ...\n"
            "class ByPath: ...\nclass Lonely: ...\nclass Unused: ...\n_private = 1\n"
        ),
        "apps/interview-runtime/src/a.py": (
            "from contracts.events import Exported as Renamed\nfrom contracts.events import messages as contract\n"
            "import contracts.events.messages\nx = contract.Direct, contract.ByModule\n"
            "y = contracts.events.messages.ByPath\n"
        ),
        "workers/notification/src/b.py": (
            "from contracts.events.messages import Direct, Exported, Lonely\nfrom contracts import events\n"
            "import contracts.events.messages as m\nx = m.ByModule, m.ByPath, events.Exported\n"
        ),
    }
    for directory in ("libs/contracts", "apps/interview-runtime", "workers/notification"):
        (tmp_path / directory).mkdir(parents=True)
        (tmp_path / directory / "pyproject.toml").touch()
    for name, source in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source, encoding="utf-8")

    assert find_lonely(tmp_path) == {
        "contracts.events.messages.Lonely": {"workers/notification"},
        "contracts.events.messages.Unused": set(),
    }
