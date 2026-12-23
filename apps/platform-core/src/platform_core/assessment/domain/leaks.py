import re
import unicodedata
from collections.abc import Iterable
from typing import Final

# So many words in a row from a reference answer are not a coincidence.
PHRASE_WORDS: Final = 4
# So many words in a row are the words of the person. The usual technical terms have at most five, for example
# "continuous integration and continuous delivery". A shorter limit would refuse them, and a sentence of an answer is
# almost always longer.
FRAGMENT_WORDS: Final = 6
# A shorter name is also an ordinary word, for example Go.
MIN_NAME_LENGTH: Final = 3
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


def repeats_words(text: str, answers: Iterable[str], own_terms: Iterable[str] = ()) -> bool:
    """Whether the text has a verbatim fragment of an answer. Case, punctuation and spaces make no difference.

    A fragment inside one of ``own_terms`` is from the template and not from the person.
    """
    fragments = _fragments(text)
    for term in own_terms:
        fragments -= _fragments(term)
    return any(not fragments.isdisjoint(_fragments(answer)) for answer in answers)


def has_name(text: str, names: Iterable[str], own_terms: Iterable[str] = ()) -> bool:
    """Whether the text has one of the names as whole words. A name that is also a term of the template is allowed."""
    words = _join_normalized(text)
    terms = [_join_normalized(term) for term in own_terms]
    return any(
        name in words and not any(name in term for term in terms)
        for name in map(_join_normalized, names)
        if len(name.strip()) >= MIN_NAME_LENGTH
    )


def _fragments(text: str) -> set[tuple[str, ...]]:
    words = _normalized_words(text)
    return {tuple(words[start : start + FRAGMENT_WORDS]) for start in range(len(words) - FRAGMENT_WORDS + 1)}


def _join_normalized(text: str) -> str:
    return f" {' '.join(_normalized_words(text))} "


def _normalized_words(text: str) -> list[str]:
    """Also join the different forms of one character and drop the invisible ones, which would split a word."""
    visible = "".join(char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf")
    return re.findall(r"[^\W_]+", visible.casefold().replace("ё", "е"))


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
