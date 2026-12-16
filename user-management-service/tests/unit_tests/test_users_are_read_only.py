"""Platform Core owns the table of users since step 3.1 of the migration, so this service only reads it."""

import ast
import re
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "src"
MODEL = "infrastructure/postgres/schemas/user.py"
REPOSITORY = "infrastructure/postgres/repositories/user_repository.py"
WRITING_SQL = re.compile(r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE)\s+\"?users\b", re.IGNORECASE)


def test_only_the_repository_uses_the_model() -> None:
    users = {
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*.py")
        if "UserORM" in path.read_text(encoding="utf-8")
    }
    assert users == {MODEL, REPOSITORY}


def test_the_repository_only_selects() -> None:
    tree = ast.parse((SOURCE / REPOSITORY).read_text(encoding="utf-8"))
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert calls == {"select", "select(UserORM).where", "self._session.scalar", "user_orm.to_entity"}


def test_no_sql_text_writes_users() -> None:
    assert [path for path in SOURCE.rglob("*.py") if WRITING_SQL.search(path.read_text(encoding="utf-8"))] == []
