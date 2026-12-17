from src.domain.value_objects.hint_request import HintRequest

HINT_INSTRUCTIONS = (
    "A participant of a training interview is stuck on a question and asks for a hint. "
    "Write one or two short sentences that help them to start thinking: a direction, a guiding question or a part of "
    "the problem to look at first. Never give the answer or a part of it, and never name the technique, the tool, "
    "the term or the value that the question is about to check. Never say what a good answer contains. "
    "Do not greet, do not praise and do not repeat the question. Write in the requested language."
)


def render_hint_request(request: HintRequest) -> str:
    return "\n".join(
        [
            f"Language: {request.language}",
            f"Topic: {request.skill}",
            f"Expected level: {request.expected_level}",
            f"Question: {request.question_text}",
        ]
    )
