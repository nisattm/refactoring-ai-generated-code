"""Small module that needs Python 3.12 (type parameters and a type alias).

Pynguin runs on Python 3.10 and cannot import it, so ``generate.sh`` falls back
to plan B (Claude only). Used to try that path (Week 8, stage 0).
"""

type Score = tuple[str, int]


def first[T](items: list[T], default: T | None = None) -> T | None:
    """First element, or ``default`` for an empty list."""
    if not items:
        return default
    return items[0]


def top_scores(scores: list[Score], limit: int = 3) -> list[Score]:
    if limit <= 0:
        raise ValueError("limit must be positive")
    ranked = sorted(scores, key=lambda s: (-s[1], s[0]))
    return ranked[:limit]


def grade(points: int) -> str:
    match points:
        case p if p < 0 or p > 100:
            raise ValueError("points out of range")
        case p if p >= 90:
            return "A"
        case p if p >= 75:
            return "B"
        case p if p >= 50:
            return "C"
        case _:
            return "F"


class Counter[K]:
    def __init__(self) -> None:
        self.counts: dict[K, int] = {}

    def add(self, key: K, amount: int = 1) -> int:
        if amount < 1:
            raise ValueError("amount must be at least 1")
        self.counts[key] = self.counts.get(key, 0) + amount
        return self.counts[key]

    def most_common(self) -> K | None:
        if not self.counts:
            return None
        return max(self.counts, key=lambda k: (self.counts[k], str(k)))
