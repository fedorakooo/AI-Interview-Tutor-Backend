from collections.abc import Sequence


def share_weights(raw: Sequence[int]) -> list[int]:
    """Turn relative numbers into whole percents that total 100. Every share is at least 1."""
    if not 0 < len(raw) <= 100:
        raise ValueError("Between 1 and 100 weights are expected")
    positive = [max(item, 1) for item in raw]
    total = sum(positive)
    shares = [max(item * 100 // total, 1) for item in positive]
    largest_first = sorted(range(len(shares)), key=lambda index: positive[index], reverse=True)
    for step in range(100 - sum(shares)):
        shares[largest_first[step % len(shares)]] += 1
    while sum(shares) > 100:
        shares[shares.index(max(shares))] -= 1
    return shares


def choose_required(required: Sequence[bool], weights: Sequence[int]) -> list[bool]:
    """A template needs a required topic. When none is marked, the heaviest one becomes required."""
    if any(required):
        return list(required)
    heaviest = weights.index(max(weights))
    return [index == heaviest for index in range(len(weights))]
