import pytest

from platform_core.assessment.domain.leaks import has_name, repeats_words
from platform_core.assessment.domain.report import without_quotes

ANSWER = "Well, I once dropped the whole production table on a Friday; nobody noticed until Monday."
RUSSIAN = "Я однажды удалил всю рабочую таблицу в пятницу, и её никто не хватился."


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("The person dropped the whole production table on a Friday.", ANSWER),
        ("DROPPED  the\nwhole — production, «table» on a friday", ANSWER),
        ("Dropped the who\u200ble production table on a Friday", ANSWER),
        ("Сотрудник однажды удалил всю рабочую таблицу в пятницу.", RUSSIAN),
        ("Удалил таблицу в пятницу, и ее никто не хватился!", RUSSIAN),
    ],
)
def test_fragment_of_an_answer_is_found_in_any_form(text: str, answer: str) -> None:
    assert repeats_words(text, ["Another answer.", answer])


@pytest.mark.parametrize(
    "term",
    [
        "role based access control",
        "continuous integration and continuous delivery",
        "atomicity, consistency, isolation and durability",
        "непрерывная интеграция и непрерывная доставка",
        "multi-version concurrency control",
    ],
)
def test_usual_term_is_not_a_fragment(term: str) -> None:
    assert not repeats_words(f"Explains {term} with confidence.", [f"We used {term}, because it was simple."])


def test_words_of_the_template_are_not_a_fragment() -> None:
    point = "the difference between optimistic and pessimistic locking"
    answer = f"I know {point} well"
    text = f"Explains {point}."
    assert repeats_words(text, [answer])
    assert not repeats_words(text, [answer], [point])
    assert repeats_words(f"{text} {ANSWER}", [answer, ANSWER], [point])


def test_employer_is_a_name_and_not_a_part_of_a_word() -> None:
    assert has_name("Used it at NorthWind.", ["Northwind"])
    assert not has_name("The northwinds are cold. Go is fast.", ["Northwind", "Go"])
    assert not has_name("Oracle needs practice.", ["Oracle"], ["Oracle databases"])


def test_text_of_a_report_without_the_words_of_the_person() -> None:
    assert without_quotes("Explains joins well.", [ANSWER]) == "Explains joins well."
    assert without_quotes('A "context manager" helps.', [ANSWER]) == 'A "context manager" helps.'
    assert without_quotes(None, [ANSWER]) is None
    assert without_quotes('You said "on a Friday; nobody noticed".', [ANSWER]) is None
    assert without_quotes("You dropped the whole production table on a Friday.", [ANSWER]) is None
