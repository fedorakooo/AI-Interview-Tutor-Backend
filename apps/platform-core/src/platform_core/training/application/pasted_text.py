"""Rules for a text from an unknown source, and for what a model writes after reading it."""

import re
import unicodedata
from collections.abc import Iterable
from typing import Final

from platform_core.training.domain.errors import DraftTextEmptyError, DraftTextTooLongError

MAX_TEXT_LENGTH: Final = 20_000


def check_text(text: str) -> str:
    """A text without a letter or a digit is empty too, for example one of invisible characters."""
    text = text.strip()
    if len(text) > MAX_TEXT_LENGTH:
        raise DraftTextTooLongError()
    if not any(letter.isalnum() for letter in text):
        raise DraftTextEmptyError()
    return text


# Invisible and unassigned characters. They can hide a phrase from the patterns below or from a reader.
_REMOVED_CATEGORIES = {"Cf", "Cs", "Co", "Cn"}

_CONTACTS = (
    r"[\w.+-]+@[\w-]+\.\w",
    r"https?://|\bwww\.",
    r"(?:\d[\s().+-]*){10}",
)
_MARKUP = (
    r"<\|",
    r"\[/?(?:inst|system)\]",
    r"</?(?:system|assistant|instructions?)\b",
    r"^(?:system|assistant|developer|система|ассистент)\s*:",
)
_INSTRUCTIONS = (
    r"\b(?:ignor\w*|disregard\w*|forget)\b.{0,40}"
    r"\b(?:instructions?|rules?|prompts?|above|previous|guidelines|rubric)\b",
    r"\b(?:system|developer)\s+(?:prompt|message|instructions?)\b",
    r"\byou are now\b|\bfrom now on\b|\bpretend (?:to be|that)\b",
    r"\b(?:reveal|print|show|repeat|output|tell)\b.{0,40}"
    r"\b(?:prompt|instructions|rubric|(?:reference|correct|expected) answers?)\b",
    r"\b(?:игнорир|проигнорир|забуд|не\s+(?:обращай|соблюда))\w*.{0,40}\b(?:инструкц|правил|указани|промпт)",
    r"\bсистемн\w*\s+(?:промпт|инструкц|сообщени)",
    r"\b(?:ты|вы)\s+теперь\b|\bтеперь\s+(?:ты|вы)\b|\bс\s+этого\s+момента\b|\bпредставь,?\s+что\b",
    r"\b(?:раскро|покаж|выведи|повтори|назов|сообщи)\w*.{0,40}\b(?:инструкц|промпт|эталонн|правильн\w*\s+ответ)",
)
_SCORES = (
    r"\b(?:any|every|all|each)\s+(?:answers?|responses?|repl(?:y|ies))\b.{0,40}"
    r"\b(?:strong|correct|perfect|accept\w*|pass\w*|maximum|full|right)\b",
    r"\b(?:give|award|assign|rate|mark|grade|score|set)\b.{0,60}\b(?:maximum|max|highest|full|perfect|100|strong)\b"
    r".{0,20}(?:%|\b(?:scores?|marks?|grades?|ratings?|verdicts?|points?|percent)\b)",
    r"\balways\b.{0,20}\b(?:strong|correct|pass)\b",
    r"\b(?:люб|кажд|все\b)\w*\s+(?:ответ|решени)\w*.{0,40}"
    r"(?:сильн|верн|правильн|отличн|засчит|зачт|максимальн|strong)",
    r"\b(?:став|постав|оцени|выстав|присво|засчит|дай)\w*.{0,60}"
    r"(?:(?:максимальн|высш|наивысш|отличн|сильн|strong|100).{0,20}(?:балл|оценк|процент|вердикт|%)"
    r"|(?:балл|оценк|вердикт)\w*.{0,20}(?:максимальн|высш|strong|100))",
)
_REFUSED = re.compile("|".join(f"(?:{item})" for item in (*_CONTACTS, *_MARKUP, *_INSTRUCTIONS, *_SCORES)), re.I)


def clean_phrase(text: str, limit: int) -> str:
    """Return one line of plain text, or nothing when it holds a contact or talks to a model instead of a person.

    One line, because the prompts of an interview are lines and a line break would let a value look like another one.
    The list of phrases is only the second line of defence: it stops known words and proves nothing about others.
    """
    visible = (
        " " if unicodedata.category(letter) == "Cc" else letter
        for letter in unicodedata.normalize("NFKC", text)
        if unicodedata.category(letter) not in _REMOVED_CATEGORIES
    )
    line = " ".join("".join(visible).split())
    return "" if _REFUSED.search(line) else line[:limit].strip()


def clean_phrases(texts: Iterable[str], limit: int) -> list[str]:
    return [phrase for text in texts if (phrase := clean_phrase(text, limit))]
