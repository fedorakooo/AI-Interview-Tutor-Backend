"""create_env.sh must give a complete .env that Compose can read, and never touch an existing one."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = re.compile(
    r"^(?:(?:POSTGRES|REDIS|RABBITMQ)_\w*PASSWORD|ASSESSMENT_INTERNAL_SERVICE_TOKEN)=(.*)$", re.MULTILINE
)
MODEL = re.compile(r"^(\w+_MODELS)=(.+)$", re.MULTILINE)
KEY = re.compile(r"-----BEGIN [A-Z ]+-----[^\"]+-----END [A-Z ]+-----")


def create(*arguments: str) -> subprocess.CompletedProcess[str]:
    command = ["bash", str(ROOT / "scripts/create_env.sh"), *arguments]
    return subprocess.run(command, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("openai", "openai:gpt-4o-mini"),
        ("openrouter", "openrouter:openai/gpt-4o-mini"),
        ("google", "google:gemini-2.0-flash"),
    ],
)
def test_settings_are_complete(tmp_path: Path, provider: str, model: str) -> None:
    example, file = (ROOT / ".env.example").read_text(encoding="utf-8"), tmp_path / "settings"
    result = create(provider, str(file))
    assert result.returncode == 0, result.stderr
    settings = file.read_text(encoding="utf-8")

    secrets = SECRET.findall(settings)
    assert len(secrets) == len(SECRET.findall(example)) == len(set(secrets))
    assert all(re.fullmatch(r"[0-9a-f]{48}", secret) for secret in secrets)
    assert not any(secret in result.stdout for secret in secrets)
    for name, header in (("PUBLIC_KEY", "PUBLIC KEY"), ("PRIVATE_KEY", "PRIVATE KEY")):
        value = rf'^{name}="-----BEGIN {header}-----\n[\w+/=\n]+-----END {header}-----"$'
        assert re.search(value, settings, re.MULTILINE), f"{name} is not a key in quotes"

    assert f"\nLLM_PROVIDER={provider}\n" in settings
    names = [name for name, _ in MODEL.findall(example)]
    assert len(names) >= 6 and MODEL.findall(settings) == [(name, model) for name in names]
    names_of = re.compile(r"^([A-Z]\w*)=", re.MULTILINE)
    # The last line of a key can end with "=" and look like a name.
    assert names_of.findall(KEY.sub("", settings)) == names_of.findall(example)


def test_existing_file_stays(tmp_path: Path) -> None:
    file = tmp_path / "settings"
    file.write_text("mine")
    result = create("openai", str(file))
    assert (result.returncode, file.read_text()) == (1, "mine")


def test_unknown_provider_is_refused(tmp_path: Path) -> None:
    assert create("other", str(tmp_path / "settings")).returncode == 2
    assert not list(tmp_path.iterdir())
