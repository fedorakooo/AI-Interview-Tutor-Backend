"""What Interview Runtime has collected during one interview."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal
from uuid import UUID

from platform_core.assessment.domain.errors import InconsistentResultError


class EvidenceLevel(StrEnum):
    STRONG = "strong"
    ADEQUATE = "adequate"
    WEAK = "weak"


@dataclass(frozen=True)
class Message:
    """A skipped answer holds a standard phrase, and not the words of the person."""

    seq: int
    role: Literal["interviewer", "candidate"]
    text: str = field(repr=False)
    is_skipped: bool = False


@dataclass(frozen=True)
class Quote:
    message_seq: int
    start: int
    end: int
    text: str = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class Evidence:
    topic_id: str
    question_seq: int
    answer_seq: int
    level: EvidenceLevel
    matched_signals: tuple[str, ...] = ()
    quotes: tuple[Quote, ...] = field(repr=False)
    reasoning: str = field(repr=False)
    is_assisted: bool = False
    # The question was about another topic.
    is_side: bool = False


@dataclass(frozen=True, kw_only=True)
class SessionResult:
    session_id: UUID
    template_version: int
    messages: Mapping[int, Message] = field(repr=False)
    evidence: tuple[Evidence, ...] = field(repr=False)
    covered: Mapping[str, tuple[str, ...]]

    def verify(self) -> None:
        """Every quote must be an exact part of an answer, and every evidence must have a question and its answer."""
        for item in self.evidence:
            self._require_role(item.question_seq, "interviewer")
            self._require_role(item.answer_seq, "candidate")
            for quote in item.quotes:
                self._require_role(quote.message_seq, "candidate")
                if not quote.text or self.messages[quote.message_seq].text[quote.start : quote.end] != quote.text:
                    raise InconsistentResultError(self.session_id, f"Quote differs from message {quote.message_seq}")

    def _require_role(self, seq: int, role: str) -> None:
        message = self.messages.get(seq)
        if message is None or message.role != role:
            raise InconsistentResultError(self.session_id, f"Message {seq} is not of the {role}")
