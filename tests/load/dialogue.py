"""Seeded texts of both sides. A marker in every answer lets the fake LLM tell sessions and turns apart."""

import random
import re

ANSWER_SENTENCES = (
    "I limit concurrent calls with a semaphore and give every call its own timeout",
    "I read the query plan before and after I add an index",
    "The queue keeps the work when the consumer restarts",
    "We measured the latency under load before we changed the pool size",
    "A retry needs an idempotency key or the operation runs twice",
    "I split the migration into two releases so that both versions work",
    "The cache has a short lifetime because stale prices cost money",
    "We found the leak by comparing heap snapshots from two hours of work",
    "I prefer a small transaction because long ones hold locks",
    "The alert fires on the error budget and not on a single failure",
    "I wrote a contract test for each consumer of the event",
    "We moved slow reports to a replica and watched the replication lag",
)
QUESTION_SENTENCES = (
    "Thank you for the explanation.",
    "That is a useful example from your work.",
    "Let us look at this topic from another side.",
    "Please describe a concrete situation and the decision that you made.",
    "Which alternatives did you compare and what made you reject them?",
    "How did you check that the change had the effect that you expected?",
    "What would you do differently with ten times more traffic?",
)
MARKER_PATTERN = re.compile(r"\[load s(\d{3}) t(\d{3})\] ([^.]+)\.")


def answer_text(seed: int, session: int, turn: int) -> str:
    """Build an answer of 4 to 10 sentences. It holds only characters that JSON does not escape."""
    rng = random.Random(f"{seed}:answer:{session}:{turn}")
    sentences = rng.sample(ANSWER_SENTENCES, rng.randint(4, 10))
    return f"[load s{session:03d} t{turn:03d}] " + " ".join(f"{sentence}." for sentence in sentences)


def question_text(rng: random.Random) -> str:
    return " ".join(rng.sample(QUESTION_SENTENCES, rng.randint(2, 4)))


def last_answer(prompt: str) -> tuple[int, int, str] | None:
    """Return the session, the turn and the first sentence of the newest answer in a prompt."""
    found = [(int(match[1]), int(match[2]), match[3]) for match in MARKER_PATTERN.finditer(prompt)]
    return max(found, key=lambda item: item[1]) if found else None
