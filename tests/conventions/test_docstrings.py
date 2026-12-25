from pathlib import Path

import pytest
from conventions_checker import ROOT, check_file, source_files


@pytest.mark.parametrize(
    ("name", "source", "expected"),
    [
        ("module.py", "answer = 42", None),
        ("module.py", '#!/usr/bin/env python3\n"""File description."""', "DOC001"),
        ("__init__.py", '"Package description."', "DOC001"),
        ("port.py", 'class Port:\n    def read(self):\n        """Wait for delivery."""', None),
        ("errors.py", 'class Missing(Exception):\n    """Raised when the session is gone."""', None),
        ("prompt.py", 'PROMPT = """\n# -------\n"""', None),
        ("worker.py", 'def run():\n    return "TEMP(example)"', None),
        ("example.py", "#!/usr/bin/python3\n# Copyright 2026", None),
        ("example.py", "  # --------------------", "DOC002"),
        ("example.py", "# Lock the account to prevent double spending.", None),
        ("example.py", "# TEMP(step-5.12): Remove after migration.", None),
        ("example.py", "# TEMP(): Remove eventually.", "DOC003"),
    ],
)
def test_convention(tmp_path: Path, name: str, source: str, expected: str | None) -> None:
    path = tmp_path / name
    path.write_text(source)
    errors = list(check_file(path))
    if expected is None:
        assert not errors
    else:
        assert len(errors) == 1
        assert expected in errors[0] and name in errors[0]


def test_source_scope(tmp_path: Path) -> None:
    app = tmp_path / "apps/example"
    for name in ("src/main.py", "migrations/versions/001.py", "tests/test_main.py", ".venv/site.py"):
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    assert list(source_files(tmp_path)) == [app / "src/main.py"]


def test_repository() -> None:
    files = set(source_files(ROOT))
    assert ROOT / "libs/contracts/shared_models/__init__.py" in files
    errors = [error for path in sorted(files) for error in check_file(path)]
    assert not errors, "\n" + "\n".join(errors)
