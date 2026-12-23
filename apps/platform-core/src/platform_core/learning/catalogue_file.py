"""The catalogue of the sources: a file in the repository that every instance loads after its start."""

import tomllib
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Annotated, Final, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.learning.addresses import get_public_host
from platform_core.learning.entities import SourceFormat

CATALOGUE: Final = Path(__file__).resolve().parent / "catalogue" / "sources.toml"


def _check_url(url: str) -> str:
    get_public_host(url)
    return url


Url = Annotated[str, StringConstraints(max_length=2000), AfterValidator(_check_url)]
# The key of a system template and the id of its topic.
TopicKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_]{0,63}\.[a-z0-9][a-z0-9_]{0,63}$")]


class CatalogueSource(BaseModel):
    """``reviewed_on`` is the day when a person opened the link. A link that was hidden until then is shown again."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: Url
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    format: SourceFormat
    level: InterviewLevel
    language: InterviewLanguage
    topics: frozenset[TopicKey] = Field(min_length=1)
    reviewed_on: date | None = None

    def without_review(self) -> Self:
        return self.model_copy(update={"reviewed_on": None})


class SourceCatalogue(BaseModel):
    """A change of the sources needs the next ``version``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = Field(ge=1)
    sources: list[CatalogueSource] = Field(min_length=1)

    @model_validator(mode="after")
    def every_link_is_listed_once(self) -> Self:
        if repeated := [url for url, count in Counter(item.url for item in self.sources).items() if count > 1]:
            raise ValueError(f"The links are repeated: {', '.join(repeated)}")
        return self


def read_source_catalogue(path: Path = CATALOGUE) -> SourceCatalogue:
    return SourceCatalogue.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
