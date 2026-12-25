from collections.abc import Sequence

from ai_providers import CallOutcome, ModelCall


def name_author(calls: Sequence[ModelCall]) -> str:
    """Return the provider and the model of the reply that was used."""
    author = [call for call in calls if call.outcome == CallOutcome.COMPLETED][-1]
    return f"{author.provider}:{author.model}"
