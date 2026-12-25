import ast
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_CLI = ROOT / "apps/platform-core/src/platform_core/migrate.py"


def source_files(root: Path) -> Iterator[Path]:
    for pattern in ("apps/*/src", "workers/*/src", "user-management-service/src", "libs/*/*"):
        for package in root.glob(pattern):
            if package.name == "src" or (package.name != "tests" and (package / "__init__.py").is_file()):
                yield from package.rglob("*.py")


def check_file(path: Path) -> Iterator[str]:
    with path.open("rb") as stream:
        tree = ast.parse(stream.read(), filename=str(path))
        if path != MIGRATION_CLI and ast.get_docstring(tree) is not None:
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
