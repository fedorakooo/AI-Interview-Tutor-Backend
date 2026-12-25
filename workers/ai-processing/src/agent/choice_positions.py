import re
from typing import Final

_EN_ORDER: Final = r"(?:first|second|third|fourth|fifth|sixth|last)"
_EN_ORDERS: Final = rf"{_EN_ORDER}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s+or\s+)(?:the\s+)?{_EN_ORDER})*"
_EN_VERDICT: Final = r"(?:not\s+)?(?:true|false|correct|incorrect|right|wrong)"
_EN_LETTERS: Final = r"(?-i:[A-F])(?![\w+#'’-])"
_RU_ORDER: Final = (
    r"(?:(?:перв|четв[её]рт|пят|шест)(?:ый|ая|ое|ые|ого|ой|ому|ом|ым|ую|ых|ыми)"
    r"|втор(?:ой|ая|ое|ые|ого|ому|ом|ым|ую|ых|ыми)"
    r"|трет(?:ий|ья|ье|ьи|ьего|ьей|ьему|ьем|ьим|ью|ьих|ьими)"
    r"|(?:пред)?последн(?:ий|яя|ее|ие|его|ей|ему|ем|им|юю|их|ими))"
)
_RU_ORDERS: Final = rf"{_RU_ORDER}(?:(?:\s*,\s*(?:и\s+)?|\s+и\s+|\s+или\s+){_RU_ORDER})*"
_RU_VERDICT: Final = r"(?:не\s*)?(?:верен|верна|верно|верны|правилен|правильна|правильно|правильны)"

# A name of a choice, or a verdict next to a number. An ordinal alone is ordinary: "the first normal form".
_POSITION: Final = re.compile(
    "|".join(
        (
            rf"\b{_EN_ORDERS}\s+(?:(?:two|three|four)\s+)?(?:options?|choices?(?!\s+(?:for|when|if|in)\b))\b",
            rf"\b{_EN_ORDERS}\s+(?:(?:two|three|four)\s+)?(?:(?:statements?|answers?|ones?)\s+)?(?:is|are)\s+"
            rf"(?:also\s+|both\s+)?{_EN_VERDICT}\b",
            rf"\b(?:options?|choices?)\s+(?:[1-6]\b|{_EN_LETTERS})",
            rf"\b(?:answers?|statements?)\s+{_EN_LETTERS}",
            rf"\b{_RU_ORDERS}\s+(?:(?:два|две|три|четыре)\s+)?(?:вариант|утверждени)\w*",
            rf"\b{_RU_ORDERS}\s+(?:ответы?\s+)?(?:тоже\s+|также\s+)?{_RU_VERDICT}\b",
            rf"\b{_RU_VERDICT}\s+(?:только\s+)?(?>{_RU_ORDERS})(?:\s+ответы?\b|\s*(?:[.,:;!?)—-]|$))",
            r"\b(?:вариант|утверждени)\w*\s+(?:№\s*)?(?:[1-6]\b|(?-i:[A-FАБВГДЕ])(?![\w+#-]))",
        )
    ),
    re.IGNORECASE,
)


def names_a_position(text: str) -> bool:
    """Tell whether the text calls a choice by its place, which is lost when the choices are mixed."""
    return _POSITION.search(text) is not None
