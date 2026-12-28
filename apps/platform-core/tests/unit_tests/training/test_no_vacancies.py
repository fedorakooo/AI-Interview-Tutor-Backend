"""A template describes a training interview, so the module knows nothing about vacancies and hiring."""

import re
from importlib.resources import files
from pathlib import Path

from platform_core.platform.db.base import Base
from platform_core.training.adapters import models

ROOT = Path(str(files("platform_core.training")))
# The pasted text about a job is only a source of topics, so the word "job" itself is allowed in the texts.
VACANCY = re.compile(r"vacanc|ваканс|hiring|\bhire|recruit|applicant|job[ _-]?(?:post|offer|opening|application)|найм")
NAME_OF_A_VACANCY = re.compile(r"(?:^|_)(?:vacanc|job|position|hiring|recruit|applica|candidate|company)")


def test_sources_and_catalogue_do_not_mention_vacancies() -> None:
    paths = [path for path in ROOT.rglob("*") if path.suffix in {".py", ".toml"}]
    assert {path.suffix for path in paths} == {".py", ".toml"}

    found = [
        f"{path.relative_to(ROOT)}:{number}: {match[0]}"
        for path in paths
        for number, line in enumerate(path.read_text(encoding="utf-8").lower().splitlines(), start=1)
        if (match := VACANCY.search(line))
    ]

    assert found == []


def test_tables_have_no_column_about_a_vacancy() -> None:
    tables = [mapper.local_table for mapper in Base.registry.mappers if mapper.class_.__module__ == models.__name__]
    assert len(tables) >= 6

    names = [str(getattr(table, "name", "")) for table in tables]
    names += [f"{table.name}.{column.name}" for table in tables for column in table.columns]
    references = [str(key.target_fullname) for table in tables for key in table.foreign_keys]

    assert [name for name in names + references if any(map(NAME_OF_A_VACANCY.search, name.split(".")))] == []
