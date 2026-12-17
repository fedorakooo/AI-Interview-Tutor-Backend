class AnswerText:
    # PostgreSQL cannot store the zero character in JSON. One character takes its place, so the quotes keep their spans.
    @staticmethod
    def normalize(text: str) -> str:
        return text.replace("\x00", "\ufffd")
