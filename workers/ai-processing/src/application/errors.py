from collections.abc import Sequence

from ai_providers import ModelCall


class ReportGoneError(Exception):
    """The report is deleted, or it needs no texts any more."""


class ReportTextsError(Exception):
    """The texts were not written. The message has no text of a person.

    ``calls`` are the model calls of this attempt, because they cost money too.
    """

    def __init__(self, code: str, *, retryable: bool, calls: Sequence[ModelCall] = ()) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.calls = tuple(calls)
