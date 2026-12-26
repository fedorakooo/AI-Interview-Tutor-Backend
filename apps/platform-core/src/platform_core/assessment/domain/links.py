import re
import unicodedata
from typing import Final

# Names such as Node.js, ASP.NET, Socket.IO, logger.info and main.py look like domains, so a bare domain counts only
# with an ending that no usual technical term has, or with a path after one that is ambiguous.
_LINKS: Final = (
    re.compile(r"\b(?:https?|ftp)://\w", re.IGNORECASE),
    re.compile(r"\bwww\.\w", re.IGNORECASE),
    # A markdown link. In code such as handlers[name](request) a word stands right before the bracket.
    re.compile(r"(?<![\w\])])\[[^\[\]\n]+\]\([^\s()]"),
    re.compile(r"\b[\w-]+\.(?:com|org|edu|ru|рф)\b(?![.-]?\w)", re.IGNORECASE),
    re.compile(r"\b[a-z0-9-]+\.(?:net|io|dev|info|me|app)/\w"),
)
# The names that the standards reserve for examples lead nowhere, and texts about HTTP and DNS need them.
_RESERVED_NAME: Final = re.compile(r"(?<![\w/-])(?:[a-z0-9-]+\.)*example\.(?:com|org|net)\b", re.IGNORECASE)


def has_link(text: str) -> bool:
    """Whether the text has an address that a person could open. The report takes its links only from the catalogue."""
    visible = "".join(char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf")
    return any(pattern.search(_RESERVED_NAME.sub("", visible)) for pattern in _LINKS)
