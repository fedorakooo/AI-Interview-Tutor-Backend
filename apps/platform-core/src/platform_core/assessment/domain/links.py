import re
import unicodedata
from typing import Final

# Names such as Node.js, ASP.NET, Socket.IO, logger.info and main.py look like domains, so a bare domain counts only
# with an ending that no usual technical term has. An ambiguous ending needs a path that only a site has, because
# kubernetes.io/hostname is a label. No pattern repeats a name of any length, so the time grows with the text only.
_EXPLICIT_LINKS: Final = (
    re.compile(r"\b(?:https?|ftp)://(?:\w|\[[0-9a-f:]+\])", re.IGNORECASE),
    re.compile(r"(?<![\w/])//[\w-]{1,63}\.\w"),
    # A markdown link to a path or a domain. In code a word stands right before the bracket, as in handlers[name](a/b).
    re.compile(
        r"(?<![\w\])])\[[^\[\]\n]{1,300}\]\(\s*<?"
        r"(?:[^\s()/]{0,100}/|(?:[\w-]{1,63}\.){1,5}[a-z]{2,63}(?:[?#:]|>?\)))",
        re.IGNORECASE,
    ),
)
_LINKS: Final = (
    re.compile(r"\bwww\.\w", re.IGNORECASE),
    re.compile(r"[\w-]\.(?:com|org|edu|ru|рф)\b(?![.-]?\w)", re.IGNORECASE),
    re.compile(
        r"[a-z0-9-]\.(?:net|io|dev|info|me|app)/"
        r"(?:docs?|documentation|learn|learning|guides?|tutorials?|blog|articles?|courses?|posts?|reference|wiki)\b",
        re.IGNORECASE,
    ),
    # Endings that no file, package or label has. They need a path too.
    re.compile(
        r"[a-z0-9-]\.(?:com?\.[a-z]{2}|co|uk|de|fr|eu|pl|nl|by|ua|kz|us|ai|guru|xyz|site|online|blog|academy)/\w",
        re.IGNORECASE,
    ),
    # These hosts use arbitrary paths. A standalone docs.rs can still be a Rust file.
    re.compile(
        r"(?<![\w-])(?:go\.dev|docs\.rs|dev\.to|bit\.ly|t\.me|youtu\.be)(?::[0-9]{1,5})?(?:/|[?#]\w)",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![\w-])(?:leetcode\.cn|neetcode\.io|roadmap\.sh)\b(?![.-]\w)", re.IGNORECASE),
)
# The names that the standards reserve for examples lead nowhere, and texts about HTTP and DNS need them.
_RESERVED_NAME: Final = re.compile(
    r"(?<![\w/-])(?:[a-z0-9-]{1,63}\.){0,5}example\.(?:com|org|net)\b(?![.-]\w)", re.IGNORECASE
)


def has_link(text: str) -> bool:
    """Whether the text has an address that a person could open. The report takes its links only from the catalogue."""
    visible = "".join(char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf")
    # NFKC maps the halfwidth ideographic full stop to U+3002, also used as a domain separator.
    visible = visible.replace("\u3002", ".")
    if any(pattern.search(visible) for pattern in _EXPLICIT_LINKS):
        return True
    checked = _RESERVED_NAME.sub(" ", visible)
    return any(pattern.search(checked) for pattern in _LINKS)
