import pytest
from src.domain.services.answer_leak_detector import AnswerLeakDetector
from src.domain.services.localized_text import FALLBACK_HINTS

from tests.fakes.control_set import CONTROL_SET, ControlQuestion


@pytest.mark.parametrize("item", CONTROL_SET, ids=lambda item: item.question[:30])
def test_reference_answer_and_its_half_are_leaks_and_the_neutral_hint_is_not(item: ControlQuestion) -> None:
    words = item.reference_answer.split()
    half = " ".join(words[: max(len(words) // 2, 4)])

    for text in (item.reference_answer, f"Remember: {item.reference_answer.upper()}!", f"Well, {half}, right?"):
        assert AnswerLeakDetector.has_leak(text, [None, item.reference_answer])
    assert not AnswerLeakDetector.has_leak(FALLBACK_HINTS[item.language], [item.reference_answer])


def test_invisible_characters_and_width_changes_do_not_hide_a_reference_phrase() -> None:
    assert AnswerLeakDetector.has_leak("Ａwait the ta\u200bsk first.", ["Await the task first."])


def test_common_words_are_not_a_leak() -> None:
    reference = "Use a semaphore around the call and gather the tasks"

    assert not AnswerLeakDetector.has_leak("Think about what happens around the call", [reference])
    assert not AnswerLeakDetector.has_leak("Anything", [None, "", "..."])


def test_part_of_a_longer_word_is_not_a_leak() -> None:
    assert not AnswerLeakDetector.has_leak("Are the calls serializables?", ["Serializable"])
