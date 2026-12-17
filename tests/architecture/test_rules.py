"""Every rule has an example of broken code, so a rule that stops working is noticed."""

from collections.abc import Callable
from pathlib import Path

import pytest
from checker import DESCRIPTIONS, Rule, check_extension, check_repository, find_problems

CORE = "apps/platform-core/src/platform_core"
RUNTIME = "apps/interview-runtime/src"
CV_WORKER = "workers/cv-analysis/src"
MAIL_WORKER = "workers/notification/src"
PYPROJECT = '[tool.poetry.dependencies]\npython = "^3.12"\nfastapi = "*"\nsqlalchemy = "*"\nshared-models = "*"\n'

# A small repository that follows every rule.
VALID = {
    "apps/platform-core/pyproject.toml": PYPROJECT,
    "apps/interview-runtime/pyproject.toml": PYPROJECT,
    "workers/cv-analysis/pyproject.toml": PYPROJECT,
    "workers/notification/pyproject.toml": PYPROJECT,
    "libs/ai_providers/pyproject.toml": PYPROJECT,
    "libs/contracts/pyproject.toml": PYPROJECT,
    "libs/ai_providers/ai_providers/models.py": "import pydantic_ai\nfrom langchain_openai import ChatOpenAI\n",
    f"{CORE}/__init__.py": "",
    f"{CORE}/public.py": "from platform_core.platform.db.base import Base\n",
    f"{CORE}/main.py": "from fastapi import FastAPI\nfrom platform_core.billing.repository import PlanRepository\n",
    f"{CORE}/platform/db/base.py": "from sqlalchemy.orm import DeclarativeBase\nclass Base(DeclarativeBase): ...\n",
    f"{CORE}/platform/outbox/models.py": "class OutboxORM:\n    __tablename__ = 'outbox'\n",
    f"{CORE}/billing/__init__.py": "",
    f"{CORE}/billing/domain/plan.py": "from dataclasses import dataclass\nfrom .money import Money\n",
    f"{CORE}/billing/domain/money.py": "class Money: ...\n",
    f"{CORE}/billing/models.py": "from platform_core.platform.db.base import Base\nclass PlanORM(Base): ...\n",
    f"{CORE}/billing/repository.py": "from .models import PlanORM\nclass PlanRepository: ...\n",
    f"{CORE}/billing/public.py": "from .repository import PlanRepository\nasync def find_plan() -> None: ...\n",
    f"{CORE}/training/service.py": (
        "from platform_core.billing import public\nfrom platform_core.billing.public import find_plan\n"
        "plan = public.find_plan\n"
    ),
    f"{CORE}/training/public.py": "",
    f"{RUNTIME}/domain/session.py": "from src.domain.clock import Clock\n",
    f"{RUNTIME}/domain/clock.py": "class Clock: ...\n",
    f"{RUNTIME}/api/routes.py": "from fastapi import APIRouter\nfrom src.domain.session import Session\n",
    f"{CV_WORKER}/main.py": "import aio_pika\n",
    f"{MAIL_WORKER}/main.py": "import aio_pika\n",
}

Write = Callable[[dict[str, str]], Path]


@pytest.fixture
def repository(tmp_path: Path) -> Write:
    def write(files: dict[str, str]) -> Path:
        for name, text in (VALID | files).items():
            path = tmp_path / "core" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return tmp_path / "core"

    return write


def test_valid_repository_has_no_violations(repository: Write) -> None:
    assert check_repository(repository({})) == []


@pytest.mark.parametrize(
    ("rule", "file", "code", "imported"),
    [
        (Rule.DOMAIN, f"{CORE}/billing/domain/bad.py", "from sqlalchemy.orm import Mapped", "sqlalchemy.orm"),
        (Rule.DOMAIN, f"{CORE}/billing/domain/bad.py", "from fastapi import Depends", "fastapi"),
        (
            Rule.DOMAIN,
            f"{CORE}/billing/domain/bad.py",
            "from ..adapters import stripe",
            "platform_core.billing.adapters.stripe",
        ),
        (Rule.DOMAIN, f"{RUNTIME}/domain/bad.py", "from pydantic import BaseModel", "pydantic"),
        (
            Rule.DOMAIN,
            f"{RUNTIME}/domain/bad.py",
            "from src.infrastructure.postgres import tables",
            "src.infrastructure.postgres.tables",
        ),
        (Rule.DOMAIN, f"{CV_WORKER}/domain/models/bad.py", "import sqlalchemy.ext.asyncio", "sqlalchemy.ext.asyncio"),
        (Rule.DOMAIN, f"{MAIL_WORKER}/domain/bad.py", "def f():\n    import boto3", "boto3"),
        (
            Rule.PUBLIC,
            f"{CORE}/training/bad.py",
            "from platform_core.billing.service import pay",
            "platform_core.billing.service.pay",
        ),
        (
            Rule.PUBLIC,
            f"{CORE}/training/bad.py",
            "from ..billing.domain.money import Money",
            "platform_core.billing.domain.money.Money",
        ),
        (Rule.PUBLIC, f"{CORE}/training/bad.py", "from platform_core import billing", "platform_core.billing"),
        (
            Rule.STORAGE,
            f"{CORE}/training/bad.py",
            "from platform_core.billing.repository import PlanRepository",
            "platform_core.billing.repository.PlanRepository",
        ),
        (
            Rule.STORAGE,
            f"{CORE}/training/bad.py",
            "import platform_core.billing.models",
            "platform_core.billing.models",
        ),
        (
            Rule.STORAGE,
            f"{CORE}/training/bad.py",
            "from platform_core.billing.public import PlanRepository",
            "platform_core.billing.public.PlanRepository",
        ),
        (
            Rule.STORAGE,
            f"{CORE}/training/bad.py",
            "from platform_core.billing import public\npublic.PlanRepository()",
            "platform_core.billing.public.PlanRepository",
        ),
        (
            Rule.STORAGE,
            f"{CORE}/training/bad.py",
            "from platform_core.platform.outbox.models import OutboxORM",
            "platform_core.platform.outbox.models.OutboxORM",
        ),
        (Rule.AI_SDK, f"{CORE}/training/bad.py", "from openai import AsyncOpenAI", "openai"),
        (Rule.AI_SDK, f"{RUNTIME}/agents/bad.py", "from pydantic_ai.models import Model", "pydantic_ai.models"),
        (
            Rule.AI_SDK,
            f"{CV_WORKER}/bad.py",
            "def f():\n    from langchain_openai import ChatOpenAI",
            "langchain_openai",
        ),
        (Rule.AI_SDK, f"{MAIL_WORKER}/bad.py", "from google import genai", "google.genai"),
        (Rule.AI_SDK, "libs/contracts/shared_models/bad.py", "import anthropic", "anthropic"),
        (Rule.COMPONENTS, f"{CORE}/training/bad.py", "from src.domain.session import Session", "src.domain.session"),
        (
            Rule.COMPONENTS,
            f"{CORE}/training/bad.py",
            "import workers.notification.src.main",
            "workers.notification.src.main",
        ),
        (Rule.COMPONENTS, f"{CORE}/main.py", "import importlib\nimportlib.import_module('src.main')", "src.main"),
        (
            Rule.COMPONENTS,
            f"{CORE}/main.py",
            "try:\n    import paid_assignments\nexcept ImportError: ...",
            "paid_assignments",
        ),
        (
            Rule.COMPONENTS,
            f"{RUNTIME}/bad.py",
            "from platform_core.billing.public import find_plan",
            "platform_core.billing.public.find_plan",
        ),
        (Rule.COMPONENTS, f"{MAIL_WORKER}/bad.py", "from apps.core import main", "apps.core"),
    ],
)
def test_violation_names_the_file_the_import_and_the_rule(
    repository: Write, rule: Rule, file: str, code: str, imported: str
) -> None:
    problems = find_problems(check_repository(repository({file: code})), set())
    assert any(
        problem.startswith(f"{file}:") and f" imports {imported}. Rule {rule}: {DESCRIPTIONS[rule]}." in problem
        for problem in problems
    ), problems


def test_cycle_between_modules_is_reported_with_its_path(repository: Write) -> None:
    root = repository({f"{CORE}/billing/service.py": "from platform_core.training.public import start\n"})
    problems = [str(item) for item in check_repository(root)]
    assert len(problems) == 2
    assert all("Rule 2: modules have no circular dependencies" in problem for problem in problems)
    assert problems[0].startswith(f"{CORE}/billing/service.py:1 imports platform_core.training.public.")
    assert "Cycle: billing -> training -> billing." in problems[0]


def test_cycle_between_the_layers_of_a_worker_is_reported(repository: Write) -> None:
    root = repository(
        {
            f"{CV_WORKER}/adapters/store.py": "from src.use_cases.analyze import Analyze\n",
            f"{CV_WORKER}/use_cases/analyze.py": "from src.services.parse import parse\n",
            f"{CV_WORKER}/services/parse.py": "from src.adapters.store import Store\n",
        }
    )
    assert {item.rule for item in check_repository(root)} == {Rule.CYCLES}


def test_exception_hides_one_violation_and_fails_when_it_is_stale(repository: Write) -> None:
    root = repository({f"{CV_WORKER}/llm.py": "import openai\n"})
    entry = (5, f"{CV_WORKER}/llm.py", "openai")
    assert find_problems(check_repository(root), {entry}) == []

    (root / CV_WORKER / "llm.py").write_text("", encoding="utf-8")
    [problem] = find_problems(check_repository(root), {entry})
    assert problem == (
        f"{CV_WORKER}/llm.py does not import openai against rule 5 any more. Remove it from exceptions.toml."
    )


def test_extension_may_use_only_the_public_modules_of_core(repository: Write, tmp_path: Path) -> None:
    root, package = repository({}), tmp_path / "paid_assignments"
    files = {
        "__init__.py": "from platform_core.public import Base\nfrom platform_core.billing.public import find_plan\n",
        "team/public.py": "",
        "report/public.py": "from paid_assignments.team.public import team\nimport httpx\n",
    }
    for name, text in files.items():
        (package / name).parent.mkdir(parents=True, exist_ok=True)
        (package / name).write_text(text, encoding="utf-8")
    assert check_extension(package, root) == []

    (package / "bad.py").write_text(
        "from platform_core.platform.db.base import Base\n"
        "from platform_core.billing.public import PlanRepository\n"
        "import openai\n"
        "import src.main\n",
        encoding="utf-8",
    )
    assert [(item.rule, item.line) for item in check_extension(package, root)] == [
        (Rule.PUBLIC, 1),
        (Rule.STORAGE, 2),
        (Rule.AI_SDK, 3),
        (Rule.COMPONENTS, 4),
    ]
