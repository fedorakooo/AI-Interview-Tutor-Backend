"""How the answers get their scores from 0 to 10. No model gives a score."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Final

from shared_models.messaging.quiz_events import CoveredPoint, QuizQuestionType

from platform_core.quizzes.entities import Answer, FlashcardRating, Grade, Question
from platform_core.quizzes.errors import InvalidAnswerError

MAX_SCORE: Final = 10
PASS_SCORE: Final = 6
RATING_SCORES: Final = {FlashcardRating.AGAIN: 0, FlashcardRating.GOOD: 7, FlashcardRating.EASY: 10}
REVIEW_INTERVALS: Final = {
    FlashcardRating.AGAIN: timedelta(days=1),
    FlashcardRating.GOOD: timedelta(days=3),
    FlashcardRating.EASY: timedelta(days=7),
}


def check_answer(question: Question, answer: Answer) -> None:
    """Raises InvalidAnswerError when the answer does not fit the type of the question."""
    if question.type in (QuizQuestionType.OPEN_QUESTION, QuizQuestionType.FLASHCARD):
        if answer.choice_ids:
            raise InvalidAnswerError("This question has no choices")
        if question.type == QuizQuestionType.OPEN_QUESTION and not answer.text:
            raise InvalidAnswerError("Write the answer in text")
        return
    if answer.text is not None:
        raise InvalidAnswerError("Send only choice_ids for this question")
    known = {item.id for item in question.choices}
    if not answer.choice_ids or not set(answer.choice_ids) <= known:
        raise InvalidAnswerError("Send choice_ids of this question")
    if question.type == QuizQuestionType.SINGLE_CHOICE and len(set(answer.choice_ids)) != 1:
        raise InvalidAnswerError("Send exactly one choice")


def grade_choices(question: Question, choice_ids: Iterable[str]) -> Grade:
    """All or nothing: a part of the right choices gives no points."""
    is_correct = set(choice_ids) == set(question.correct_choice_ids)
    return Grade(score=MAX_SCORE if is_correct else 0, is_correct=is_correct)


def grade_open_answer(question: Question, text: str, covered: Iterable[CoveredPoint], feedback: str) -> Grade:
    """Count the points that are proved by the words of the person.

    The model reads an untrusted answer, so it only points at the words. A point without a quote from the answer does
    not count, and neither does an unknown one.
    """
    said = _normalize(text)
    points = {
        item.point - 1
        for item in covered
        if item.point <= len(question.rubric) and (quote := _normalize(item.quote)) and quote in said
    }
    score = round(MAX_SCORE * len(points) / len(question.rubric))
    return Grade(
        score=score, is_correct=score >= PASS_SCORE, covered_points=tuple(sorted(points)), feedback=feedback or None
    )


def grade_flashcard(rating: FlashcardRating) -> Grade:
    return Grade(score=RATING_SCORES[rating], is_correct=rating != FlashcardRating.AGAIN)


def plan_review(rating: FlashcardRating, now: datetime) -> datetime:
    return now + REVIEW_INTERVALS[rating]


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())
