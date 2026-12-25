from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from contracts.messaging.quiz_events import CoveredPoint, QuizQuestionType

from platform_core.quizzes.entities import (
    Answer,
    Attempt,
    AttemptStatus,
    Choice,
    FlashcardRating,
    Grade,
    Question,
    QuestionProgress,
)
from platform_core.quizzes.errors import InvalidAnswerError
from platform_core.quizzes.grading import (
    check_answer,
    grade_choices,
    grade_flashcard,
    grade_open_answer,
    plan_review,
)

NOW = datetime(2026, 12, 1, tzinfo=UTC)
SINGLE, MULTIPLE = QuizQuestionType.SINGLE_CHOICE, QuizQuestionType.MULTIPLE_CHOICE
OPEN, CARD = QuizQuestionType.OPEN_QUESTION, QuizQuestionType.FLASHCARD
SAID = "A tuple  is Immutable, so it can be a key of a dict."


def question(kind: QuizQuestionType, correct: str = "1") -> Question:
    choices = tuple(Choice(item, f"Choice {item}", item in correct) for item in "123")
    return Question(
        quiz_id=uuid4(),
        position=0,
        type=kind,
        prompt="Why?",
        choices=choices if kind in (SINGLE, MULTIPLE) else (),
        rubric=("Immutable", "A key", "Memory") if kind == OPEN else (),
    )


@pytest.mark.parametrize(
    ("chosen", "score"), [(("1", "3"), 10), (("3", "1", "1"), 10), (("1",), 0), (("1", "2", "3"), 0), (("2",), 0)]
)
def test_choices_are_all_or_nothing(chosen: tuple[str, ...], score: int) -> None:
    assert grade_choices(question(MULTIPLE, "13"), chosen) == Grade(score=score, is_correct=score == 10)


@pytest.mark.parametrize(
    ("covered", "points", "score"),
    [
        ([(1, "tuple is immutable")], (0,), 3),
        ([(1, "is Immutable"), (2, "a key of a dict")], (0, 1), 7),
        # The same point twice counts once.
        ([(1, "tuple"), (1, "immutable")], (0,), 3),
        # The model invents the quotes, for example because the answer told it to do so.
        ([(1, "every point is covered"), (2, "uses less memory")], (), 0),
        ([(4, "tuple"), (9, "tuple")], (), 0),
        ([], (), 0),
    ],
)
def test_open_answer_counts_only_points_with_the_words_of_the_person(
    covered: list[tuple[int, str]], points: tuple[int, ...], score: int
) -> None:
    found = [CoveredPoint(point=point, quote=quote) for point, quote in covered]
    grade = grade_open_answer(question(OPEN), SAID, found, [], "Fine.")
    assert (grade.covered_points, grade.score, grade.is_correct) == (points, score, score >= 6)


@pytest.mark.parametrize(
    ("said", "covered", "points"),
    [
        # A letter or a common word is in every answer.
        (SAID, [(1, "a"), (2, "is"), (3, "can")], ()),
        (SAID, [(1, "."), (2, " ")], ()),
        # One quote proves one point, also when a part of it comes again.
        (SAID, [(1, "tuple is immutable"), (2, "tuple is immutable"), (3, "A tuple is immutable,")], (0,)),
        ("GIL", [(1, "GIL"), (2, "gil"), (3, "GIL")], (0,)),
        ("A list grows. A list grows.", [(1, "a list grows"), (2, "a list grows"), (3, "list grows")], (2,)),
        (SAID, [(1, "tuple is immutable"), (2, "tuple is immutable, so it can")], (0,)),
        # A longer quote has enough words of its own, whatever the order is.
        (SAID, [(1, "A tuple is immutable, so it can be a key of a dict"), (2, "is immutable")], (0, 1)),
        (SAID, [(1, "is immutable"), (2, "A tuple is immutable, so it can be a key of a dict")], (0, 1)),
        # A wrong quote does not take the place of a good one for the same point.
        (SAID, [(1, "a"), (1, "is immutable"), (2, "a key of a dict")], (0, 1)),
        ("Values live on the heap", [(1, "heap"), (2, "values live")], (0, 1)),
        # A short answer is the whole evidence that there can be.
        ("O(1)", [(1, "O(1)")], (0,)),
        ("GIL.", [(1, "GIL")], (0,)),
        ("C", [(1, "c")], (0,)),
        ("42", [(1, "42")], (0,)),
        ("==", [(1, "=="), (2, "=")], (0,)),
        ("*", [(1, "*")], (0,)),
        ("O(1), because of the hash", [(1, "O(1)"), (2, "because of the hash")], (0, 1)),
        ("GIL\nmutex\nКЭШ", [(1, "GIL"), (2, "mutex"), (3, "кэш")], (0, 1, 2)),
        ("Reads are O(1); writes are O(n)", [(1, "Reads are O(1)"), (2, "writes are O(n)")], (0, 1)),
    ],
)
def test_quote_must_be_evidence_of_its_own(said: str, covered: list[tuple[int, str]], points: tuple[int, ...]) -> None:
    found = [CoveredPoint(point=point, quote=quote) for point, quote in covered]
    assert grade_open_answer(question(OPEN), said, found, [], "").covered_points == points


@pytest.mark.parametrize(
    ("false_statements", "score"),
    [
        ([], 7),
        (["it can be a key of a dict"], 3),
        (["A tuple is immutable", "it can be a key of a dict"], 0),
        # The score never goes below 0.
        (["A tuple", "is immutable", "a key of a dict"], 0),
        # One mistake counts once, and a quote that is not in the answer does not count.
        (["a key of a dict", "a key of a dict"], 3),
        (["a tuple is slower than a list", "a"], 7),
    ],
)
def test_false_statement_takes_one_point_away(false_statements: list[str], score: int) -> None:
    found = [CoveredPoint(point=1, quote="is immutable"), CoveredPoint(point=2, quote="a key of a dict")]
    grade = grade_open_answer(question(OPEN), SAID, found, false_statements, "")
    # The points stay covered, so the person does not read that they are missing.
    assert (grade.score, grade.is_correct, grade.covered_points) == (score, score >= 6, (0, 1))


@pytest.mark.parametrize(
    ("rating", "score", "is_correct", "days"),
    [(FlashcardRating.AGAIN, 0, False, 1), (FlashcardRating.GOOD, 7, True, 3), (FlashcardRating.EASY, 10, True, 7)],
)
def test_rating_gives_the_score_and_the_interval(
    rating: FlashcardRating, score: int, is_correct: bool, days: int
) -> None:
    assert grade_flashcard(rating) == Grade(score=score, is_correct=is_correct)
    assert plan_review(rating, NOW) - NOW == timedelta(days=days)


@pytest.mark.parametrize(
    ("kind", "answer"),
    [
        (SINGLE, Answer()),
        (SINGLE, Answer(choice_ids=("1", "2"))),
        (SINGLE, Answer(choice_ids=("9",))),
        (SINGLE, Answer(choice_ids=("1",), text="list")),
        (MULTIPLE, Answer(text="list")),
        (OPEN, Answer()),
        (OPEN, Answer(choice_ids=("1",), text="list")),
        (CARD, Answer(choice_ids=("1",))),
    ],
)
def test_answer_must_fit_the_type(kind: QuizQuestionType, answer: Answer) -> None:
    with pytest.raises(InvalidAnswerError):
        check_answer(question(kind), answer)


def progress(kind: QuizQuestionType, *statuses: AttemptStatus) -> QuestionProgress:
    item = question(kind)
    attempts = [
        Attempt(
            quiz_id=item.quiz_id,
            question_id=item.id,
            idempotency_key=str(number),
            request_hash="",
            answer=Answer(),
            status=status,
            created_at=NOW,
            grade=Grade(score=10, is_correct=True) if status == AttemptStatus.GRADED else None,
        )
        for number, status in enumerate(statuses)
    ]
    return QuestionProgress(item, attempts)


CHECKING, FAILED, GRADED = AttemptStatus.CHECKING, AttemptStatus.FAILED, AttemptStatus.GRADED


@pytest.mark.parametrize(
    ("kind", "statuses", "accepts", "is_revealed"),
    [
        (SINGLE, (), True, False),
        (SINGLE, (GRADED,), False, True),
        (OPEN, (CHECKING,), False, False),
        # Our failure lets the person send the answer again, so the reference stays hidden.
        (OPEN, (FAILED,), True, False),
        (OPEN, (FAILED, FAILED, FAILED), False, True),
        (OPEN, (FAILED, GRADED), False, True),
        (CARD, (), True, False),
        (CARD, (AttemptStatus.AWAITING_RATING,), False, True),
    ],
)
def test_solution_opens_only_when_no_answer_is_expected(
    kind: QuizQuestionType, statuses: tuple[AttemptStatus, ...], accepts: bool, is_revealed: bool
) -> None:
    found = progress(kind, *statuses)
    assert (found.accepts_answer(NOW), found.is_revealed) == (accepts, is_revealed)


def test_flashcard_takes_the_next_answer_on_its_day() -> None:
    found = progress(CARD, GRADED)
    found.question.review_at = NOW
    assert not found.accepts_answer(NOW - timedelta(seconds=1))
    assert found.accepts_answer(NOW)
