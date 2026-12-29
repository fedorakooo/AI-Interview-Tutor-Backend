import re
import unicodedata
from typing import Final

# Names such as Node.js, ASP.NET, Socket.IO, logger.info and main.py look like domains, so a bare domain counts only
# with an ending that no usual technical term has. An ambiguous ending needs a path that only a site has, because
# kubernetes.io/hostname is a label. No pattern repeats a name of any length, so the time grows with the text only.
_LINKS: Final = (
    re.compile(r"\b(?:https?|ftp)://\w", re.IGNORECASE),
    re.compile(r"\bwww\.\w", re.IGNORECASE),
    # A markdown link to a path or a domain. In code a word stands right before the bracket, as in handlers[name](a/b).
    re.compile(r"(?<![\w\])])\[[^\[\]\n]{1,300}\]\((?:[^\s()/]{0,100}/|(?:[\w-]{1,63}\.){1,5}[a-z]{2,10}\))", re.I),
    re.compile(r"[\w-]\.(?:com|org|edu|ru|рф)\b(?![.-]?\w)", re.IGNORECASE),
    re.compile(
        r"[a-z0-9-]\.(?:net|io|dev|info|me|app)/"
        r"(?:docs?|documentation|learn|learning|guides?|tutorials?|blog|articles?|courses?|posts?|reference|wiki)\b",
        re.IGNORECASE,
    ),
    # These hosts use arbitrary package names as paths. A standalone docs.rs can still be a Rust file.
    re.compile(r"(?<![\w-])(?:go\.dev|docs\.rs)(?::[0-9]{1,5})?(?:/|[?#]\w)", re.IGNORECASE),
    re.compile(r"\b(?:bit\.ly/|t\.me/|youtu\.be/|leetcode\.cn\b|roadmap\.sh\b)", re.IGNORECASE),
)
# The names that the standards reserve for examples lead nowhere, and texts about HTTP and DNS need them.
_RESERVED_NAME: Final = re.compile(r"(?<![\w/-])(?:[a-z0-9-]{1,63}\.){0,5}example\.(?:com|org|net)\b", re.IGNORECASE)


def has_link(text: str) -> bool:
    """Whether the text has an address that a person could open. The report takes its links only from the catalogue."""
    visible = "".join(char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf")
    # NFKC maps the halfwidth ideographic full stop to U+3002, also used as a domain separator.
    checked = _RESERVED_NAME.sub("", visible.replace("\u3002", "."))
    return any(pattern.search(checked) for pattern in _LINKS)
