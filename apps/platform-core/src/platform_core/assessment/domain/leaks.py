import re
from collections.abc import Iterable
from typing import Final

# So many words in a row from a reference answer are not a coincidence.
PHRASE_WORDS: Final = 4
# Words of the old hiring report and of our own data that a person must not read.
INTERNAL_MARKERS: Final = ("red flag", "recruiter note", "not_assessed")


def has_reference_answer(text: str, reference_answers: Iterable[str], quotes: Iterable[str]) -> bool:
    """A phrase that the person has said is in ``quotes``, so it gives nothing away."""
    words = _join(text)
    said = [_join(quote) for quote in quotes]
    return any(
        phrase in words and not any(phrase in quote for quote in said)
        for reference in reference_answers
        for phrase in _phrases(reference)
    )


def has_internal_marker(text: str) -> bool:
    lowered = text.casefold()
    return any(marker in lowered for marker in INTERNAL_MARKERS)


def _phrases(reference: str) -> list[str]:
    words = _words(reference)
    if not words:
        return []
    last_start = max(len(words) - PHRASE_WORDS, 0)
    return [f" {' '.join(words[start : start + PHRASE_WORDS])} " for start in range(last_start + 1)]


def _join(text: str) -> str:
    """Spaces on both sides keep a part of a longer word from matching."""
    return f" {' '.join(_words(text))} "


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())
