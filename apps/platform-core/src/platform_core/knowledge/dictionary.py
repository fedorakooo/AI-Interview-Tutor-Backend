"""The names of one skill. The file in the repository joins the synonyms, so ``Postgres`` is ``PostgreSQL``."""

import re
import tomllib
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

CATALOGUE: Final = Path(__file__).resolve().parent / "catalogue" / "skills.toml"
MAX_KEY_LENGTH: Final = 200

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def normalize_name(name: str) -> str:
    """Ignore the case, the spaces and the punctuation. The signs stay in ``C++`` and ``C#``.

    The result has no dot, so it never looks like the key of a topic of a system template.
    """
    plain = unicodedata.normalize("NFKC", name).casefold().replace("ё", "е")
    words = re.sub(r"[^\w+#]|_", " ", plain).split()
    return (" ".join(words) or "unnamed")[:MAX_KEY_LENGTH].strip()


class SkillEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Name
    synonyms: list[Name] = Field(min_length=1)


class SkillDictionary:
    def __init__(self, entries: Iterable[SkillEntry] = ()) -> None:
        self._keys: dict[str, str] = {}
        self._names: dict[str, str] = {}
        for entry in entries:
            key = normalize_name(entry.name)
            self._names[key] = entry.name
            for name in {key, *map(normalize_name, entry.synonyms)}:
                if name in self._keys:
                    raise ValueError(f"The skill name is repeated: {name}")
                self._keys[name] = key

    @classmethod
    def from_file(cls, content: Mapping[str, list[dict[str, object]]]) -> Self:
        return cls(SkillEntry.model_validate(item) for item in content["skills"])

    def find_key(self, name: str) -> str:
        """Return the key of a skill by the title of a topic. An unknown title is a skill of its own."""
        return self.resolve(normalize_name(name))

    def resolve(self, key: str) -> str:
        return self._keys.get(key, key)

    def get_name(self, key: str) -> str | None:
        return self._names.get(key)


def read_skill_dictionary(path: Path = CATALOGUE) -> SkillDictionary:
    return SkillDictionary.from_file(tomllib.loads(path.read_text(encoding="utf-8")))
