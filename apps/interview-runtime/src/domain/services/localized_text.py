SKIP_TEXTS = {"en": "I don't know, next question", "ru": "Не знаю, дальше"}
FALLBACK_HINTS = {
    "en": "Think of a situation from your practice where this mattered, and reason about it step by step.",
    "ru": "Вспомните случай из практики, где это было важно, и рассуждайте по шагам.",
}


class LocalizedText:
    @staticmethod
    def skip(language: str) -> str:
        return SKIP_TEXTS.get(language[:2], SKIP_TEXTS["en"])

    @staticmethod
    def fallback_hint(language: str) -> str:
        return FALLBACK_HINTS.get(language[:2], FALLBACK_HINTS["en"])
