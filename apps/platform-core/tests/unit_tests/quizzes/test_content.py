"""The rules of the old ExerciseValidator, now with the reasons as codes."""

from typing import Any
from uuid import uuid4

import pytest
from shared_models.messaging.quiz_events import GeneratedQuestion

from platform_core.quizzes.content import build_questions
from platform_core.quizzes.errors import MalformedQuizError

RIGHT, WRONG, OTHER = (
    {"text": "list", "is_correct": True},
    {"text": "set", "is_correct": False},
    {"text": "dict", "is_correct": False},
)


def single(**changes: Any) -> dict[str, Any]:
    return {"type": "single_choice", "prompt": "Which one is mutable?", "choices": [RIGHT, WRONG, OTHER], **changes}


def opened(**changes: Any) -> dict[str, Any]:
    question = {"type": "open_question", "prompt": "Why?", "reference_answer": "Because", "rubric": ["One", "Two"]}
    return {**question, **changes}


def card(**changes: Any) -> dict[str, Any]:
    return {"type": "flashcard", "prompt": "GIL", "reference_answer": "Global interpreter lock", **changes}


def build(*items: dict[str, Any], count: int | None = None) -> Any:
    return build_questions(uuid4(), [GeneratedQuestion(**item) for item in items], count or len(items))


def test_valid_quiz_keeps_its_order_and_only_the_parts_of_each_type() -> None:
    many = single(type="multiple_choice", prompt="Which ones?", choices=[RIGHT, {**OTHER, "is_correct": True}, WRONG])
    questions = build(single(reference_answer="leak", rubric=["leak"]), many, opened(), card(rubric=["leak"]))

    assert [item.position for item in questions] == [0, 1, 2, 3]
    assert [len(item.correct_choice_ids) for item in questions] == [1, 2, 0, 0]
    assert (questions[0].reference_answer, questions[0].rubric) == (None, ())
    assert (questions[2].rubric, questions[3].rubric) == (("One", "Two"), ())
    assert "list" not in repr(questions) and "interpreter" not in repr(questions)


def test_position_of_the_right_choice_does_not_follow_the_model() -> None:
    ids = {tuple(build(single())[0].correct_choice_ids) for _ in range(200)}
    assert ids == {("1",), ("2",), ("3",)}


@pytest.mark.parametrize(
    ("question", "reason"),
    [
        (single(prompt="  "), "WRONG_PROMPT"),
        (single(prompt="x" * 2001), "WRONG_PROMPT"),
        (single(choices=[]), "WRONG_CHOICES"),
        (single(choices=[RIGHT]), "WRONG_CHOICES"),
        (single(choices=[RIGHT, {"text": " ", "is_correct": False}]), "WRONG_CHOICES"),
        (single(choices=[RIGHT, {"text": "LIST ", "is_correct": False}]), "REPEATED_CHOICE"),
        (single(choices=[WRONG, OTHER]), "WRONG_CORRECT_CHOICES"),
        (single(choices=[RIGHT, {**WRONG, "is_correct": True}, OTHER]), "WRONG_CORRECT_CHOICES"),
        (single(type="multiple_choice", choices=[WRONG, OTHER]), "WRONG_CORRECT_CHOICES"),
        (single(type="multiple_choice", choices=[RIGHT, {**WRONG, "is_correct": True}]), "WRONG_CORRECT_CHOICES"),
        (opened(reference_answer=None), "NO_REFERENCE_ANSWER"),
        (opened(rubric=["One"]), "WRONG_RUBRIC"),
        (opened(rubric=["One", " "]), "WRONG_RUBRIC"),
        (card(reference_answer=" "), "NO_REFERENCE_ANSWER"),
    ],
)
def test_one_broken_question_refuses_the_quiz(question: dict[str, Any], reason: str) -> None:
    with pytest.raises(MalformedQuizError, match=reason):
        build(card(prompt="A good one"), question)


def test_wrong_number_and_repeated_questions_are_refused() -> None:
    with pytest.raises(MalformedQuizError, match="WRONG_COUNT"):
        build(card(), count=2)
    with pytest.raises(MalformedQuizError, match="REPEATED_QUESTION"):
        build(card(), card(prompt=" gil"))
