"""How the answers get their scores from 0 to 10. No model gives a score."""

import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Final

from contracts.messaging.quiz_events import CoveredPoint, QuizQuestionType

from platform_core.quizzes.entities import Answer, FlashcardRating, Grade, Question
from platform_core.quizzes.errors import InvalidAnswerError

MAX_SCORE: Final = 10
PASS_SCORE: Final = 6
# Letters and digits. A shorter quote, such as "a" or "the", is in almost every answer. The limit stays low, because a
# right quote can be one word, such as "heap", and a person must not lose the point for it.
MIN_EVIDENCE: Final = 4
# "O(1)" and "GIL" have less, so they count when they are a whole statement of the answer.
MIN_STATEMENT: Final = 2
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


def grade_open_answer(
    question: Question, text: str, covered: Iterable[CoveredPoint], false_statements: Iterable[str], feedback: str
) -> Grade:
    """Count the points that are proved by the words of the person. Every false statement takes one point away.

    The model reads an untrusted answer, so it only points at the words. A point without a quote from the answer does
    not count, and neither does an unknown one. Every point needs words of its own, so one
    quote never proves two points. The false statements follow the same rules.
    """
    points = _find_proved_points(text, [item for item in covered if item.point <= len(question.rubric)])
    mistakes = _find_proved_points(
        text, [CoveredPoint(point=number, quote=quote) for number, quote in enumerate(false_statements, start=1)]
    )
    score = round(MAX_SCORE * max(len(points) - len(mistakes), 0) / len(question.rubric))
    return Grade(
        score=score, is_correct=score >= PASS_SCORE, covered_points=tuple(sorted(points)), feedback=feedback or None
    )


def grade_flashcard(rating: FlashcardRating) -> Grade:
    return Grade(score=RATING_SCORES[rating], is_correct=rating != FlashcardRating.AGAIN)


def plan_review(rating: FlashcardRating, now: datetime) -> datetime:
    return now + REVIEW_INTERVALS[rating]


def _find_proved_points(text: str, covered: Iterable[CoveredPoint]) -> set[int]:
    """Most of a quote must be words that no other point has used.

    The short quotes choose first, so a long one that contains them still counts with the rest of its words.
    """
    said = _normalize(text)
    statements = {_trim(item) for line in text.splitlines() for item in re.split(r"[.,;:!?](?:\s|$)", line)}
    quotes = [(_trim(item.quote), item.point - 1) for item in covered]
    points: set[int] = set()
    used_places: set[int] = set()
    for quote, point in sorted(quotes, key=lambda item: (len(item[0]), *item)):
        letters = sum(letter.isalnum() for letter in quote)
        is_whole = quote == _trim(text) or (letters >= MIN_STATEMENT and quote in statements)
        if point in points or not quote or not (letters >= MIN_EVIDENCE or is_whole):
            continue
        found = [
            range(item.start(), item.start() + len(quote)) for item in re.finditer(f"(?={re.escape(quote)})", said)
        ]
        own = [sum(place not in used_places for place in places) for places in found]
        if max(own, default=0) * 2 > len(quote):
            points.add(point)
            # Words that the answer repeats prove nothing new.
            used_places.update(*found)
    return points


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def _trim(text: str) -> str:
    """Drop the punctuation around the words. An answer such as "*" has nothing else and stays."""
    plain = _normalize(text)
    return plain.strip(" .,;:!?\"'`«»“”*•-") or plain
