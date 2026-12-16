"""Architecture rules of section 5.11 of docs/architecture-review-summary.md, checked on the syntax tree.

Rule 7, the compatibility of messages, is checked in libs/contracts/tests/test_compatibility.py.

Only the standard library is needed, so a closed repository can run this file from a checkout of the core:
    python tests/architecture/checker.py                         checks this repository
    python tests/architecture/checker.py --extension <package>   checks a package that extends Platform Core
"""

import argparse
import ast
import sys
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
EXCEPTIONS_FILE = Path(__file__).with_name("exceptions.toml")

CORE_DIRECTORY = "apps/platform-core"
CORE_PACKAGE = "platform_core"
# The technical base of Core. Every module may use it directly.
CORE_PLATFORM = "platform"

AI_LIBRARY_DIRECTORY = "libs/ai_providers"
# A package such as langchain_openai counts as a part of langchain.
AI_SDKS = (
    "anthropic",
    "cohere",
    "google.genai",
    "google.generativeai",
    "groq",
    "langchain",
    "langgraph",
    "litellm",
    "mistralai",
    "ollama",
    "openai",
    "pydantic_ai",
)
# First names of an import from Runtime or a worker. Their package is called "src".
SERVICE_PACKAGES = {"apps", "src", "workers"}
# Import names of a dependency when they differ from its name in pyproject.toml.
IMPORT_NAMES = {"aioboto3": {"aioboto3", "botocore"}, "fastapi": {"fastapi", "starlette"}}
STORAGE_FILES = {"models", "orm", "repository", "repositories"}


class Rule(IntEnum):
    DOMAIN = 1
    CYCLES = 2
    PUBLIC = 3
    STORAGE = 4
    AI_SDK = 5
    COMPONENTS = 6


DESCRIPTIONS = {
    Rule.DOMAIN: "domain imports only the standard library and its own domain",
    Rule.CYCLES: "modules have no circular dependencies",
    Rule.PUBLIC: "another module is imported only through its public.py",
    Rule.STORAGE: "ORM models and repositories of another module are not available",
    Rule.AI_SDK: f"only {AI_LIBRARY_DIRECTORY} imports AI SDKs",
    Rule.COMPONENTS: "Core, Runtime and workers do not import each other, and Core does not import paid modules",
}


@dataclass(frozen=True)
class Import:
    """``module`` is absolute. ``name`` is the attribute that is taken from it, ``alias`` is its local name."""

    module: str
    name: str | None
    alias: str | None
    line: int

    @property
    def target(self) -> str:
        return f"{self.module}.{self.name}" if self.name else self.module


@dataclass(frozen=True)
class Violation:
    rule: Rule
    file: str
    imported: str
    line: int
    reason: str

    @property
    def key(self) -> tuple[int, str, str]:
        return self.rule, self.file, self.imported

    def __str__(self) -> str:
        description = DESCRIPTIONS[self.rule]
        return f"{self.file}:{self.line} imports {self.imported}. Rule {self.rule}: {description}. {self.reason}"


@dataclass(frozen=True)
class Component:
    """A package that is deployed or shipped on its own."""

    base: Path
    directory: str
    source: Path
    package: str
    rules: frozenset[Rule] = frozenset(Rule)
    # The top-level packages are business modules with a public.py. Otherwise they are layers of one module.
    has_modules: bool = False

    def files(self) -> Iterator[Path]:
        for path in sorted(self.source.rglob("*.py")):
            if not {"tests", ".venv", "venv"} & set(path.relative_to(self.source).parts):
                yield path

    def module_name(self, path: Path) -> str:
        parts = path.relative_to(self.source).with_suffix("").parts
        return ".".join((self.package, *(parts[:-1] if parts[-1] == "__init__" else parts)))

    def owns(self, module: str) -> bool:
        return module.split(".")[0] == self.package

    def find(self, module: str) -> Path | None:
        """Return the file of one of the modules of this component."""
        path = self.source.joinpath(*module.split(".")[1:])
        return next((item for item in (path.with_suffix(".py"), path / "__init__.py") if item.is_file()), None)

    def contains(self, module: str) -> bool:
        """A folder without __init__.py is a module too."""
        return self.owns(module) and (
            self.find(module) is not None or self.source.joinpath(*module.split(".")[1:]).is_dir()
        )

    def imports(self, path: Path) -> list[Import]:
        is_package = path.name == "__init__.py"
        return [self._deepen(item) for item in read_imports(path, self.module_name(path), is_package)]

    def _deepen(self, item: Import) -> Import:
        """In ``from package import thing`` the thing can be a module."""
        return Import(item.target, None, item.alias, item.line) if item.name and self.contains(item.target) else item


def read_imports(path: Path, module: str, is_package: bool) -> tuple[Import, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = module.split(".") if is_package else module.split(".")[:-1]
    found: list[Import] = []
    for node in ast.walk(tree):
        match node:
            case ast.Import():
                found.extend(Import(alias.name, None, alias.asname or alias.name, node.lineno) for alias in node.names)
            case ast.ImportFrom():
                parents = package[: len(package) - node.level + 1] if node.level else []
                source = ".".join([*parents, *([node.module] if node.module else [])])
                found.extend(
                    Import(source, alias.name, alias.asname or alias.name, node.lineno) for alias in node.names
                )
            case ast.Call(
                func=ast.Name(id="import_module" | "__import__") | ast.Attribute(attr="import_module"),
                args=[ast.Constant(value=str(name)), *_],
            ):
                found.append(Import(name, None, None, node.lineno))
    return (*found, *_attributes_of_public(tree, found))


def _attributes_of_public(tree: ast.AST, imports: Iterable[Import]) -> Iterator[Import]:
    """``from package import public`` followed by ``public.Thing`` imports the thing."""
    targets = {item.alias: item.target for item in imports if item.alias and item.target.endswith(".public")}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and (target := targets.get(ast.unparse(node.value))):
            yield Import(target, node.attr, None, node.lineno)


class Checker:
    def __init__(self, components: Iterable[Component], core: Component) -> None:
        self._components = list(components)
        self._core = core
        self._core_dependencies = _declared_packages(core)

    def violations(self) -> list[Violation]:
        found: dict[tuple[int, str, str], Violation] = {}
        for component in self._components:
            for violation in self._check(component):
                found.setdefault(violation.key, violation)
        return sorted(found.values(), key=lambda item: item.key)

    def _check(self, component: Component) -> Iterator[Violation]:
        edges: dict[str, set[str]] = defaultdict(set)
        crossing: list[tuple[str, str, str, Import]] = []
        for path in component.files():
            file = path.relative_to(component.base).as_posix()
            unit = path.relative_to(component.source).with_suffix("").parts[0]
            for item in component.imports(path):
                is_internal = component.owns(item.module) or self._core.owns(item.module)
                for rule, reason in self._check_import(component, path, item):
                    if rule in component.rules:
                        # "from google import genai" is the only case where a library module is in the name.
                        by_name = is_internal or item.module == "google"
                        yield Violation(rule, file, item.target if by_name else item.module, item.line, reason)
                target = _unit(item.module)
                if component.owns(item.module) and target and target != unit:
                    edges[unit].add(target)
                    crossing.append((file, unit, target, item))
        if Rule.CYCLES in component.rules:
            for file, unit, target, item in crossing:
                if path_back := _find_path(edges, target, unit):
                    yield Violation(
                        Rule.CYCLES, file, item.module, item.line, f"Cycle: {' -> '.join([unit, *path_back])}."
                    )

    def _check_import(self, component: Component, path: Path, item: Import) -> Iterator[tuple[Rule, str]]:
        if (domain := _domain_of(component, path)) and not _is_inside(item.module, domain):
            if item.module.split(".")[0] not in sys.stdlib_module_names:
                yield Rule.DOMAIN, "Move the dependency out of the domain or hide it behind an interface."
        if component.directory != AI_LIBRARY_DIRECTORY and _is_ai_sdk(item.target):
            yield Rule.AI_SDK, "Use the provider library."
        yield from self._check_components(component, item)
        yield from self._check_modules(component, path, item)

    def _check_components(self, component: Component, item: Import) -> Iterator[tuple[Rule, str]]:
        root = item.module.split(".")[0]
        if component.owns(item.module) or root in sys.stdlib_module_names:
            return
        if component is self._core:
            if root not in self._core_dependencies:
                yield Rule.COMPONENTS, (
                    f"{root} is not a dependency of Core. A paid module is loaded from the configuration. If this is"
                    " a library, add it to pyproject.toml, and to IMPORT_NAMES when its import name is different."
                )
        elif root in SERVICE_PACKAGES or (root == self._core.package and not component.has_modules):
            yield Rule.COMPONENTS, "Use a shared contract, an internal API or an event."

    def _check_modules(self, component: Component, path: Path, item: Import) -> Iterator[tuple[Rule, str]]:
        if not component.has_modules:
            return
        if component.owns(item.module):
            owner, parts = component, path.relative_to(component.source).parts
            unit = _unit(item.module)
            # The files next to the modules wire the application, so they may see every module.
            if len(parts) == 1 or unit in {"", parts[0]} or (component.source / f"{unit}.py").is_file():
                return
            public = {f"{component.package}.{unit}.public"}
            is_free = component is self._core and unit == CORE_PLATFORM
        elif self._core.owns(item.module):
            owner, unit, is_free = self._core, _unit(item.module), False
            public = {f"{self._core.package}.public", f"{self._core.package}.{unit}.public"}
        else:
            return
        if _is_storage(owner, item.module, item.name):
            yield Rule.STORAGE, "Ask the owner of the data through a function in its public.py."
        elif not is_free and item.module not in public:
            yield Rule.PUBLIC, f"Allowed: {' or '.join(sorted(public))}."


def _unit(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 else ""


def _is_inside(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _is_ai_sdk(target: str) -> bool:
    return any(_is_inside(target, sdk) or target.startswith(f"{sdk}_") for sdk in AI_SDKS)


def _domain_of(component: Component, path: Path) -> str | None:
    folders = path.relative_to(component.source).parts[:-1]
    if "domain" not in folders:
        return None
    return ".".join((component.package, *folders[: folders.index("domain") + 1]))


def _find_path(edges: Mapping[str, set[str]], start: str, end: str) -> list[str] | None:
    """Breadth-first search, so the shortest cycle is reported."""
    paths, seen = [[start]], {start}
    for path in paths:
        if path[-1] == end:
            return path
        for target in sorted(edges.get(path[-1], set()) - seen):
            seen.add(target)
            paths.append([*path, target])
    return None


def _is_storage(component: Component, module: str, name: str | None) -> bool:
    """Follow the import to the place where the name is defined: public.py can pass on a class of another file."""
    if STORAGE_FILES & set(module.split(".")[2:]):
        return True
    path = component.find(module)
    if path is None or name is None:
        return False
    for item in component.imports(path):
        if item.alias == name and component.owns(item.module):
            return _is_storage(component, item.module, item.name)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    definition = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name), None)
    return definition is not None and (name.endswith("Repository") or _is_orm_model(definition))


def _is_orm_model(definition: ast.ClassDef) -> bool:
    targets = [target for node in definition.body if isinstance(node, ast.Assign) for target in node.targets]
    return any(isinstance(target, ast.Name) and target.id == "__tablename__" for target in targets)


def _declared_packages(component: Component) -> frozenset[str]:
    project = tomllib.loads((component.base / component.directory / "pyproject.toml").read_text(encoding="utf-8"))
    names = project["tool"]["poetry"]["dependencies"]
    return frozenset().union(*(IMPORT_NAMES.get(name, {name.lower().replace("-", "_")}) for name in names))


def find_components(repository: Path) -> list[Component]:
    """Find every application, worker and library, so a new one is checked without a change here."""

    def is_component(path: Path) -> bool:
        return (path / "pyproject.toml").is_file()

    components = []
    for path in sorted(filter(is_component, [*repository.glob("apps/*"), *repository.glob("workers/*")])):
        source, directory = path / "src", path.relative_to(repository).as_posix()
        if directory == CORE_DIRECTORY:
            components.append(Component(repository, directory, source / CORE_PACKAGE, CORE_PACKAGE, has_modules=True))
        else:
            components.append(Component(repository, directory, source, "src"))
    # The old service is removed in step 5.12, and libraries have no modules, so only the AI rule is useful there.
    for path in sorted(filter(is_component, [*repository.glob("libs/*"), repository / "user-management-service"])):
        directory = path.relative_to(repository).as_posix()
        components.append(Component(repository, directory, path, path.name, frozenset({Rule.AI_SDK})))
    return components


def check_repository(repository: Path) -> list[Violation]:
    components = find_components(repository)
    return Checker(components, _core_of(components)).violations()


def check_extension(package: Path, repository: Path = REPOSITORY) -> list[Violation]:
    """Check a package of another repository that Core loads from its configuration."""
    package = package.resolve()
    extension = Component(package.parent, package.name, package, package.name, has_modules=True)
    return Checker([extension], _core_of(find_components(repository))).violations()


def _core_of(components: Iterable[Component]) -> Component:
    return next(item for item in components if item.directory == CORE_DIRECTORY)


def read_exceptions(path: Path = EXCEPTIONS_FILE) -> set[tuple[int, str, str]]:
    rules = tomllib.loads(path.read_text(encoding="utf-8"))
    return {
        (int(rule.removeprefix("rule-")), file, imported)
        for rule, files in rules.items()
        for file, imports in files.items()
        for imported in imports
    }


def find_problems(violations: Iterable[Violation], exceptions: set[tuple[int, str, str]]) -> list[str]:
    """Return the violations that are not excepted, and the exceptions that are no longer needed."""
    violations = list(violations)
    problems = [str(violation) for violation in violations if violation.key not in exceptions]
    for rule, file, imported in sorted(exceptions - {violation.key for violation in violations}):
        problems.append(
            f"{file} does not import {imported} against rule {rule} any more. Remove it from {EXCEPTIONS_FILE.name}."
        )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--extension", type=Path, help="package folder of an extension of Platform Core")
    extension: Path | None = parser.parse_args().extension
    if extension is None:
        problems = find_problems(check_repository(REPOSITORY), read_exceptions())
    elif (extension / "__init__.py").is_file():
        problems = find_problems(check_extension(extension), set())
    else:
        parser.error(f"{extension} is not a Python package")
    print("\n".join(problems) or "No architecture violations")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
