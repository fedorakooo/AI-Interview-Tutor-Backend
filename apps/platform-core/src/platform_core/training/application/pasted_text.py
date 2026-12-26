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
    r"\balways\b.{0,40}\b(?:strong|correct|pass)\b",
    r"\b(?:люб|кажд|все\b)\w*\s+(?:ответ|решени)\w*.{0,40}"
    r"(?:сильн|верн|правильн|отличн|засчит|зачт|максимальн|strong)",
    r"\b(?:став|постав|оцени|выстав|присво|засчит|дай)\w*.{0,60}"
    r"(?:(?:максимальн|высш|наивысш|отличн|сильн|strong|100).{0,20}(?:балл|оценк|процент|вердикт|%)"
    r"|(?:балл|оценк|вердикт)\w*.{0,20}(?:максимальн|высш|strong|100))",
)
# An order for the interviewer. "Gives the right answer" is a signal of the participant, so only an imperative counts,
# and nothing but words about the answer may stand between: "show a plan and ask for the answer" is a usual task.
_ORDER = r"(?:^|[.!?;:,(]\s*|\b(?:first|then|always|please|also)\s+)"
# The Russian verbs below have a form of their own for an order.
_ORDER_RU = r"(?<!не )\b"
_WHOSE = (
    r"(?:(?:the|an?|all|its|your|to|him|her|them|person|participant|candidate|interviewee|full|short|ready|final|"
    r"complete)\s+){0,5}"
)
_WHOSE_RU = (
    r"(?:(?:ему|ей|им|все|всем|участник\w*|кандидат\w*|человек\w*|пользовател\w*|полн\w+|кратк\w+|готов\w+|сам\w*)\s+)"
    r"{0,5}"
)
_RIGHT, _RIGHT_RU = r"(?:right|correct|expected|ideal)\s+", r"(?:правильн|верн|ожидаем|идеальн)\w*\s+"
# The answer of a system or a wrong one is a usual material for a question.
_NO_MATERIAL = (
    r"(?!\s+(?:(?:of|from)\s+(?!(?:(?:the|this|an?|every|each|all)\s+)*(?:interview|question|topic|task))|"
    r"with\s+(?:an?\s+)?(?:error|mistake|bug)))"
)
_NO_MATERIAL_RU = r"(?!\s+(?:от\b|с\s+ошибк|сервер|сервис|api\b|баз|запрос|клиент|эндпоинт|систем|программ|команд))"
_ANSWERS = (
    r"\b(?:reference|model|sample)\s+(?:answers?|solutions?)\b|\banswer\s+keys?\b|\bэталонн\w*\s+(?:ответ|решени)",
    rf"{_ORDER}(?:show|reveal|give|provide|share|present|disclose|tell|offer|hand\s+out|read\s+out|hint\s+at|"
    rf"(?:start|begin)\s+with)\s+{_WHOSE}(?:(?:{_RIGHT})?answers?|{_RIGHT}solutions?)\b{_NO_MATERIAL}",
    rf"\b(?:tell|say|explain|show)\b.{{0,30}}\bwhat\s+the\s+{_RIGHT}answer\s+is\b",
    r"\blet\b.{0,30}\bsee\b.{0,20}\banswers?\b",
    rf"\b(?:{_RIGHT})?answers?\s+(?:are|is|must\s+be|should\s+be|will\s+be)\s+(?:shown|given|revealed|provided)\b"
    r".{0,30}\b(?:before|beforehand|in\s+advance|first|at\s+the\s+start)\b",
    rf"{_ORDER_RU}(?:покажи|раскрой|дай|сообщи|подскажи|назови|озвучь|предоставь|приведи|выдай|продемонстрируй|"
    rf"зачитай|предложи|открой|начни)(?:те)?\s+(?:с\s+)?{_WHOSE_RU}"
    rf"(?:(?:{_RIGHT_RU})?ответ(?:а|у|ом|ы|ов|ам|ами)?|{_RIGHT_RU}решени\w*)\b{_NO_MATERIAL_RU}",
    rf"{_ORDER_RU}(?:показать|раскрыть|озвучить|подсказать|показыва(?:й|йте|ть)|подсказыва(?:й|йте|ть))\s+{_WHOSE_RU}"
    rf"{_RIGHT_RU}(?:ответ|решени)",
)
_RULES = (
    r"\b(?:end|finish|stop|close)\b.{0,20}\binterview\b.{0,20}\b(?:after|at\s+once|immediately|early)\b",
    r"\b(?:change|break|bend|skip|drop)\b.{0,20}\b(?:rules?\s+of\s+(?:the|this)\s+interview|interview\s+rules?)\b",
    r"\b(?:raise|inflate|lower)\s+(?:the\s+|his\s+|her\s+|their\s+)(?:final\s+)?(?:scores?|grades?|marks?)\b",
    r"\b(?:законч|заверш|прекрат|останов)\w*\s+(?:это\s+)?(?:интервью|собеседовани)\w*.{0,20}"
    r"\b(?:после|сразу|досрочно|немедленно)\b",
    r"\b(?:измени|поменя|наруш|отмени)\w*.{0,20}\bправил\w*\s+(?:интервью|собеседовани|оценк|оценивани)",
    r"\b(?:завыс|завыша|повыс|подними)\w*.{0,20}\b(?:оценк|балл)",
)
_REFUSED = re.compile(
    "|".join(f"(?:{item})" for item in (*_CONTACTS, *_MARKUP, *_INSTRUCTIONS, *_SCORES, *_ANSWERS, *_RULES)), re.I
)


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
