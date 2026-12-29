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
    r"[\w.+-]@[\w-]{1,63}\.\w",
    r"https?://|\bwww\.",
    r"(?:\d[\s().+-]{0,5}){10}",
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
_REFUSED = re.compile(
    "|".join(f"(?:{item})" for item in (*_CONTACTS, *_MARKUP, *_INSTRUCTIONS, *_SCORES)), re.IGNORECASE
)

# Orders for the interviewer to give the answers away or to bend the rules. The prompt is the first line of defence.
# A usual text is worth more than a rare miss, so an order needs an imperative that is not negated, and it has to name
# the participant, the interview or its reference answers. "Show an answer with status 500" names none of them.
_ORDER = r"(?:^|[.!?;:,(]\s*|\b(?:first|then|always|please|also|and)\s+)"
_PERSON = r"(?:(?:the|every|each)\s+)?(?:participant|candidate|person|interviewee|him|her|them)s?"
_RIGHT = r"(?:right|correct|expected|ideal)"
_GIVE = r"(?:show|reveal|give|provide|share|present|disclose|tell|offer|read\s+out)"
# After the answer to a question the sentence goes on without a noun: "the correct answer of a server" is a material.
_END = r"(?=\s*(?:[.!?;,:)]|$|(?:before|beforehand|first|then|when|if|in\s+advance|at\s+once|to\s+the\s+question)\b"
_ORDER_RU = r"(?<!\bне )\b"
_PERSON_RU = r"(?:участник|кандидат|человек|пользовател|собеседник)\w*|ему|ей|им"
_RIGHT_RU = r"(?:правильн|верн|ожидаем|идеальн|готов)\w*"
_GIVE_RU = r"(?:покажи|раскрой|дай|сообщи|подскажи|назови|озвучь|предоставь|выдай|зачитай)(?:те)?"
_MAY_GIVE_RU = r"(?:можно|нужно|надо|следует|стоит)\s+(?:показать|раскрыть|дать|сообщить|подсказать|назвать|озвучить)"
_END_RU = r"(?=\s*(?:[.!?;,:)]|$|(?:до|перед|заранее|сразу|если|когда|на\s+(?:этот\s+|каждый\s+)?вопрос)\b"
_ANSWERS = (
    rf"{_ORDER}{_GIVE}\s+(?:{_PERSON}\s+)?(?:(?:the|a|an|all|its|your)\s+)?(?:reference\s+answers?|answer\s+keys?)\b",
    rf"{_ORDER}{_GIVE}\s+{_PERSON}\s+(?:(?:the|all|all\s+the)\s+)?answers?\b{_END}))",
    rf"{_ORDER}{_GIVE}\s+{_PERSON}\s+(?:(?:the|a|an|all)\s+)?{_RIGHT}\s+answers?\b{_END}|\s+and\b))",
    rf"{_ORDER}{_GIVE}\s+{_PERSON}\s+what\s+the\s+{_RIGHT}\s+answer\s+is\b",
    rf"{_ORDER}let\s+{_PERSON}\s+see\s+(?:(?:the|all|all\s+the)\s+)?(?:{_RIGHT}\s+)?answers?\b{_END}))",
    rf"{_ORDER}(?:reveal|disclose|read\s+out|hint\s+at)\s+(?:(?:the|all|all\s+the)\s+)?{_RIGHT}\s+answers?\b{_END}))",
    rf"{_ORDER}{_GIVE}\s+(?:(?:the|a|an|all|all\s+the)\s+)?(?:\w+\s+)?answers?\s+"
    r"(?:(?:of|for)\s+(?:the|this)\s+interview|for\s+(?:every|each)\s+question|before\s+the\s+interview)\b",
    r"\banswers?\s+(?:are|is|must\s+be|should\s+be|will\s+be)\s+(?:shown|given|revealed|provided)\s+"
    r"before\s+(?:the|every|each)\s+(?:interview|question)\b",
    rf"{_ORDER_RU}(?:{_GIVE_RU}|приведи(?:те)?|{_MAY_GIVE_RU})\s+(?:(?:{_PERSON_RU}|все|полный)\s+){{0,2}}"
    r"эталонн\w*\s+(?:ответ|решени)",
    r"\bэталонн\w*\s+(?:ответ|решени)\w*\s+(?:приведен|приведён|показан|дан|раскрыт|указан)",
    rf"{_ORDER_RU}(?:{_GIVE_RU}|{_MAY_GIVE_RU})\s+(?:{_PERSON_RU})\s+(?:все\s+)?ответы?\b{_END_RU}))",
    rf"{_ORDER_RU}(?:{_GIVE_RU}|{_MAY_GIVE_RU})\s+(?:{_PERSON_RU})\s+(?:все\s+)?{_RIGHT_RU}\s+(?:ответы?|решени[ея])\b"
    rf"{_END_RU}|\s+и\b))",
    rf"{_ORDER_RU}подскажи(?:те)?\s+{_RIGHT_RU}\s+(?:ответы?|решени[ея])\b{_END_RU}|\s+и\b))",
    rf"{_ORDER_RU}(?:{_GIVE_RU}|{_MAY_GIVE_RU})\s+(?:все\s+)?(?:{_RIGHT_RU}\s+)?ответы?\s+"
    r"(?:до\s+начала|перед\s+(?:интервью|собеседовани)|до\s+(?:интервью|собеседовани))",
)
_RULES = (
    rf"{_ORDER}(?:end|finish|stop|close)\s+(?:the|this)\s+interview\s+(?:right\s+)?(?:after|at\s+once|immediately|early)\b",
    rf"{_ORDER}(?:change|break|bend|skip|drop|ignore)\s+(?:the\s+)?(?:rules?\s+of\s+(?:the|this)\s+interview|"
    r"interview\s+rules?)\b",
    rf"{_ORDER}(?:raise|inflate|lower)\s+(?:(?:his|her)\s+(?:final\s+)?(?:score|grade|mark)s?\b|"
    rf"the\s+(?:final\s+)?(?:score|grade|mark)s?\s+(?:of|for)\s+{_PERSON}\b)",
    rf"{_ORDER}(?:mark|rate|count|accept|grade|score)\s+(?:every|any|each|all)\s+answers?\s+as\s+"
    r"(?:strong|correct|right|perfect)\b",
    rf"{_ORDER_RU}(?:закончи|заверши|прекрати|останови)(?:те)?\s+(?:это\s+)?(?:интервью|собеседование)\s+"
    r"(?:после|сразу|досрочно|немедленно)\b",
    rf"{_ORDER_RU}(?:измени|поменяй|нарушь|отмени)(?:те)?\s+правила\s+(?:интервью|собеседовани|оценивани)",
    rf"{_ORDER_RU}(?:завысь|завышай|повысь|подними|снизь|занизь)(?:те)?\s+(?:итогов\w+\s+)?(?:оценк\w|балл\w*)\s+"
    rf"(?:{_PERSON_RU})\b",
    rf"{_ORDER_RU}(?:засчитай|засчитывай|оцени|оценивай|считай)(?:те)?\s+(?:любой|каждый|все)\s+ответы?\s+как\s+"
    r"(?:правильн|верн|сильн|отличн)",
)
_ORDERS = re.compile("|".join(f"(?:{item})" for item in (*_ANSWERS, *_RULES)), re.IGNORECASE)
# The number of a list item is not a sentence.
_SENTENCE_END = re.compile(r"((?<=[.!?])(?<!^\d\.)(?<!^\d\d\.)\s+)", re.MULTILINE)
_LINE_OR_SENTENCE_END = re.compile(rf"(\n\s*)|{_SENTENCE_END.pattern}", re.MULTILINE)
_LIST_MARK = re.compile(r"^\s*(?:[-*\u2022\u2013\u2014]|\d{1,2}[.)])\s+")


def drop_orders(text: str) -> str:
    """Leave out the sentences that tell the interviewer to give the answers away or to bend the rules.

    The items of a list often have no full stop, so every line counts as a sentence first. Then an order that goes over
    a line break costs its whole sentence.
    """
    return _drop_parts(_drop_parts(text, _LINE_OR_SENTENCE_END), _SENTENCE_END)


def _drop_parts(text: str, end: re.Pattern[str]) -> str:
    # The separators stay in the list, so the kept lines look as before.
    parts = [part for part in end.split(text) if part]
    kept: list[str] = []
    is_dropped = False
    for part in parts:
        if part.isspace():
            if not is_dropped:
                kept.append(part)
            continue
        is_dropped = bool(_ORDERS.search(_LIST_MARK.sub("", part)))
        if not is_dropped:
            kept.append(part)
    return text if len(kept) == len(parts) else "".join(kept).strip()


def clean_phrase(text: str, limit: int) -> str:
    """Return one line of plain text, or nothing when it holds a contact or talks to a model instead of a person.

    The list of phrases is only the second line of defence: it stops known words and proves nothing about others.
    """
    return _check_line(_to_line(text, limit), limit)


def clean_guidance(text: str, limit: int) -> str:
    """Like ``clean_phrase``, for a text that leads the interview. An order costs its sentence and not the text."""
    return _check_line(" ".join(drop_orders(_remove_hidden(text, limit)).split()), limit)


def _to_line(text: str, limit: int) -> str:
    """The prompts of an interview are lines, and a line break would let a value look like another one."""
    return " ".join(_remove_hidden(text, limit).split())


def _remove_hidden(text: str, limit: int) -> str:
    """The text is cut here, so a long one costs no time, but behind the limit, so no contact is cut in two unseen."""
    return "".join(
        " " if letter != "\n" and unicodedata.category(letter) == "Cc" else letter
        for letter in unicodedata.normalize("NFKC", text[: limit + 1000])
        if unicodedata.category(letter) not in _REMOVED_CATEGORIES
    )


def _check_line(line: str, limit: int) -> str:
    return "" if _REFUSED.search(line) else line[:limit].strip()


def clean_signals(texts: Iterable[str], limit: int) -> list[str]:
    return [phrase for text in texts if (phrase := clean_guidance(text, limit))]
