import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from conventions_checker import ROOT


def missing_links(document: Path) -> list[str]:
    errors = []
    fenced = False
    for number, line in enumerate(document.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        if fenced:
            continue
        for match in re.finditer(r"\]\(<?([^\s)>]+)>?(?: \"[^\"]*\")?\)", line):
            target = urlsplit(match[1])
            if target.scheme or target.netloc or not target.path:
                continue
            if not (document.parent / unquote(target.path)).exists():
                errors.append(f"{document}:{number}: fix broken link to {match[1]}")
    return errors


def test_relative_links(tmp_path: Path) -> None:
    document = tmp_path / "guide.md"
    document.write_text("[local](guide.md#start) [web](https://example.org) [missing](bad.md)")
    assert missing_links(document) == [f"{document}:1: fix broken link to bad.md"]


def test_documentation_links() -> None:
    names = ("README.md", "AGENTS.md", "CLAUDE.md", "apps/interview-runtime/AGENTS.md")
    documents = [ROOT / name for name in names]
    for path in (ROOT / "docs").rglob("*.md"):
        # Check managed documents and the generated index. Legacy snapshots may link to retired code.
        if path.name == "index.md" or path.read_text(encoding="utf-8").startswith("---\n"):
            documents.append(path)
    errors = [error for document in documents for error in missing_links(document)]
    assert not errors, "\n" + "\n".join(errors)
