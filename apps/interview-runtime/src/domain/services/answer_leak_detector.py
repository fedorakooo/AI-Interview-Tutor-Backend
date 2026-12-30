import re
import unicodedata
from collections.abc import Iterable

# So many words in a row from the reference answer are not a coincidence.
PHRASE_WORDS = 4


class AnswerLeakDetector:
    @staticmethod
    def has_leak(text: str, reference_answers: Iterable[str | None]) -> bool:
        words = f" {' '.join(AnswerLeakDetector._words(text))} "
        return any(
            f" {phrase} " in words
            for reference in reference_answers
            if reference
            for phrase in AnswerLeakDetector._phrases(reference)
        )

    @staticmethod
    def _phrases(reference: str) -> list[str]:
        words = AnswerLeakDetector._words(reference)
        if not words:
            return []
        last_start = max(len(words) - PHRASE_WORDS, 0)
        return [" ".join(words[start : start + PHRASE_WORDS]) for start in range(last_start + 1)]

    @staticmethod
    def _words(text: str) -> list[str]:
        visible = "".join(char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf")
        return re.findall(r"\w+", visible.casefold())
