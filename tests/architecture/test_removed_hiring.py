"""The product trains people and hires nobody, so the words of the removed hiring flow must not come back."""

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from checker import REPOSITORY

WORDS = re.compile(
    r"vacanc|candidate_?invitation|human_?decision|employer_?assessment|moderator|red[_ ]?flag|final_?verdict"
    r"|mongo|(?-i:\bTEMP\()",
    re.IGNORECASE,
)
SKIPPED_DIRECTORIES = {"venv", "__pycache__", "node_modules"}
# A migration that has been applied never changes, and a lock file lists the options of other projects.
SKIPPED_PATHS = ("/migrations/versions/", "/poetry.lock")
# These files name the words to check that they are gone, except the catalogue: MongoDB is a skill.
ALLOWED = {
    "apps/interview-runtime/tests/unit_tests/infrastructure/postgres/test_interview_event_repository.py": {"red_flag"},
    "apps/interview-runtime/tests/unit_tests/test_architecture.py": {"vacanc"},
    "apps/platform-core/src/platform_core/knowledge/catalogue/skills.toml": {"mongo"},
    "apps/platform-core/src/platform_core/assessment/domain/leaks.py": {"red flag"},
    "apps/platform-core/tests/integration_tests/assessment/test_reports.py": {"red flag"},
    "apps/platform-core/tests/integration_tests/test_migrations.py": {
        "candidate_invitation",
        "human_decision",
        "moderator",
        "mongo",
        "vacanc",
    },
    "apps/platform-core/tests/unit_tests/assessment/test_report.py": {"red flag"},
    "apps/platform-core/tests/unit_tests/training/test_catalogue_files.py": {"red_flag"},
    "apps/platform-core/tests/unit_tests/training/test_no_vacancies.py": {"vacanc"},
    "apps/platform-core/tests/unit_tests/training/test_template_drafter.py": {"red_flag", "red flag", "vacanc"},
}


def find_words(text: str) -> set[str]:
    return {match.group().lower() for match in WORDS.finditer(text)}


def read_files(repository: Path) -> Iterator[tuple[str, str]]:
    for root in ("apps", "workers", "libs"):
        for folder, directories, names in os.walk(repository / root):
            directories[:] = [
                item for item in directories if not item.startswith(".") and item not in SKIPPED_DIRECTORIES
            ]
            for name in names:
                path = Path(folder, name)
                file = path.relative_to(repository).as_posix()
                if not any(item in f"/{file}" for item in SKIPPED_PATHS):
                    yield file, path.read_text(encoding="utf-8", errors="ignore")


def test_nothing_of_the_hiring_flow_is_left() -> None:
    texts = dict(read_files(REPOSITORY))
    assert len(texts) > 500
    assert {file: words for file, text in texts.items() if (words := find_words(f"{file}\n{text}"))} == ALLOWED


@pytest.mark.parametrize(
    "text",
    [
        "class VacancyORM: ...",
        "candidate_invitation_id",
        "class CandidateInvitation: ...",
        "HUMAN_DECISION",
        "EMPLOYER_ASSESSMENT_DEMO=1",
        "UserRole.MODERATOR",
        "red_flags: list[str]",
        "final_verdict",
        "# TEMP(step-9.9): Remove later.",
        "from pymongo import MongoClient",
    ],
)
def test_the_words_are_recognized(text: str) -> None:
    assert find_words(text)


@pytest.mark.parametrize("text", ["workspace_invitations", "verdict", "attempt(", "the candidate answers"])
def test_other_words_are_free(text: str) -> None:
    assert not find_words(text)
