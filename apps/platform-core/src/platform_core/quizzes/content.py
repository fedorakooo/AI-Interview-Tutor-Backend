"""The rules that a generated quiz must keep. One broken question refuses the whole quiz."""

import random
from collections.abc import Sequence
from typing import Final
from uuid import UUID

from shared_models.messaging.quiz_events import GeneratedChoice, GeneratedQuestion, QuizQuestionType

from platform_core.quizzes.entities import Choice, Question
from platform_core.quizzes.errors import MalformedQuizError

MAX_PROMPT_LENGTH: Final = 2000
MAX_CHOICE_LENGTH: Final = 500
MAX_CHOICES: Final = 6
MIN_RUBRIC_POINTS: Final = 2
MAX_RUBRIC_POINTS: Final = 10
CHOICE_TYPES: Final = (QuizQuestionType.SINGLE_CHOICE, QuizQuestionType.MULTIPLE_CHOICE)


def build_questions(quiz_id: UUID, generated: Sequence[GeneratedQuestion], expected_count: int) -> list[Question]:
    """Return the questions as they are stored. Raises MalformedQuizError."""
    if len(generated) != expected_count:
        raise MalformedQuizError("WRONG_COUNT")
    if len({_normalize(item.prompt) for item in generated}) != len(generated):
        raise MalformedQuizError("REPEATED_QUESTION")
    return [_build(quiz_id, position, item) for position, item in enumerate(generated)]


def _build(quiz_id: UUID, position: int, item: GeneratedQuestion) -> Question:
    if not item.prompt or len(item.prompt) > MAX_PROMPT_LENGTH:
        raise MalformedQuizError("WRONG_PROMPT")
    is_choice, is_open = item.type in CHOICE_TYPES, item.type == QuizQuestionType.OPEN_QUESTION
    if is_choice:
        _check_choices(item)
    elif not item.reference_answer:
        raise MalformedQuizError("NO_REFERENCE_ANSWER")
    if is_open and not (MIN_RUBRIC_POINTS <= len(item.rubric) <= MAX_RUBRIC_POINTS and all(item.rubric)):
        raise MalformedQuizError("WRONG_RUBRIC")
    return Question(
        quiz_id=quiz_id,
        position=position,
        type=item.type,
        prompt=item.prompt,
        choices=_shuffle(item.choices) if is_choice else (),
        reference_answer=None if is_choice else item.reference_answer,
        rubric=tuple(item.rubric) if is_open else (),
        explanation=item.explanation or None,
    )


def _check_choices(item: GeneratedQuestion) -> None:
    texts = [choice.text for choice in item.choices]
    if not 2 <= len(texts) <= MAX_CHOICES or not all(0 < len(text) <= MAX_CHOICE_LENGTH for text in texts):
        raise MalformedQuizError("WRONG_CHOICES")
    if len({_normalize(text) for text in texts}) != len(texts):
        raise MalformedQuizError("REPEATED_CHOICE")
    correct = sum(choice.is_correct for choice in item.choices)
    if correct == 0 or correct == len(texts) or (item.type == QuizQuestionType.SINGLE_CHOICE and correct != 1):
        raise MalformedQuizError("WRONG_CORRECT_CHOICES")


def _shuffle(choices: Sequence[GeneratedChoice]) -> tuple[Choice, ...]:
    """The models like to put the right choice first, so neither the order nor the ids come from the model."""
    mixed = random.sample(choices, len(choices))
    return tuple(Choice(str(number), item.text, item.is_correct) for number, item in enumerate(mixed, start=1))


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())
