import ast
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIRECTORIES = ("apps", "infra", "libs", "scripts", "tests", "workers")
SKIPPED_DIRECTORIES = {".venv", "__pycache__", "node_modules"}
SUFFIXES = {".ini", ".py", ".sh", ".toml", ".yaml", ".yml"}
ALLOWED_HEADER = re.compile(r"#\s*(?:Copyright|SPDX-|syntax=|shellcheck |TEMP\()")


def source_files(root: Path) -> Iterator[Path]:
    yield from root.glob("docker-compose*.yaml")
    for directory in DIRECTORIES:
        for folder, folders, names in (root / directory).walk():
            folders[:] = [name for name in folders if name not in SKIPPED_DIRECTORIES]
            yield from (folder / name for name in names if name == "Dockerfile" or Path(name).suffix in SUFFIXES)


def check_file(path: Path) -> Iterator[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    first = 1 if lines and lines[0].startswith("#!") else 0
    if len(lines) > first and lines[first].startswith("#") and not ALLOWED_HEADER.match(lines[first]):
        yield f"{path}:{first + 1}: DOC001 Remove the file description. Keep constraints local."
    if path.suffix == ".py":
        yield from _check_python(path)


def _check_python(path: Path) -> Iterator[str]:
    with path.open("rb") as stream:
        tree = ast.parse(stream.read(), filename=str(path))
        # Alembic shows the description of a revision in its history.
        if path.parent.name != "versions" and ast.get_docstring(tree) is not None:
            yield f"{path}:{tree.body[0].lineno}: DOC001 Remove the module description. Keep constraints local."
        stream.seek(0)
        for token in tokenize.tokenize(stream.readline):
            if token.type != tokenize.COMMENT:
                continue
            text = token.string[1:].strip()
            if re.fullmatch(r"[-=]{6,}", text):
                yield f"{path}:{token.start[0]}: DOC002 Remove the decorative separator."
            if text.startswith("TEMP(") and not re.match(r"TEMP\([^)\s]+\):\s+\S", text):
                yield f"{path}:{token.start[0]}: DOC003 Use TEMP(step-ID): reason for temporary code."
