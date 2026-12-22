import tomllib
from pathlib import Path

from platform_core.training.application.content import CatalogueFile

CATALOGUE = Path(__file__).resolve().parents[1] / "catalogue"


def read_catalogue(folder: Path = CATALOGUE) -> list[CatalogueFile]:
    """The name of a file is the key of its template."""
    files = []
    for path in sorted(folder.glob("*.toml")):
        content = tomllib.loads(path.read_text(encoding="utf-8"))
        version = content.pop("version")
        files.append(CatalogueFile.model_validate({"key": path.stem, "version": version, "template": content}))
    return files
