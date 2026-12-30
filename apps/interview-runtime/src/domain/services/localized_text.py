SKIP_TEXTS = {"en": "I don't know, next question", "ru": "Не знаю, дальше"}
FALLBACK_HINTS = {
    "en": "Think of a situation from your practice where this mattered, and reason about it step by step.",
    "ru": "Вспомните случай из практики, где это было важно, и рассуждайте по шагам.",
}


class LocalizedText:
    @staticmethod
    def next_question(language: str, skill: str | None) -> str:
        if not skill:
            if language[:2] == "ru":
                return "Какую техническую задачу вы недавно решили и как проверили результат?"
            return "What technical problem did you solve recently and how did you verify the result?"
        if language[:2] == "ru":
            return f"Как вы применяли на практике навык «{skill}»?"
        return f"How have you used {skill} in practice?"

    @staticmethod
    def closing(language: str) -> str:
        if language[:2] == "ru":
            return "Спасибо за участие. Собеседование завершено."
        return "Thank you for your time. The interview is complete."

    @staticmethod
    def skip(language: str) -> str:
        return SKIP_TEXTS.get(language[:2], SKIP_TEXTS["en"])

    @staticmethod
    def fallback_hint(language: str) -> str:
        return FALLBACK_HINTS.get(language[:2], FALLBACK_HINTS["en"])
