"""Small text statistics module (standard library only), the third sample for
trying test generation on several modules at once (generate_many.sh)."""

import re
from collections import Counter

WORD = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü']+")


def words(text: str) -> list[str]:
    return [w.lower() for w in WORD.findall(text)]


def word_count(text: str) -> int:
    return len(words(text))


def top_words(text: str, n: int = 3, stop: set[str] | None = None) -> list[tuple[str, int]]:
    if n < 1:
        raise ValueError("n must be at least 1")
    stop = stop or set()
    counts = Counter(w for w in words(text) if w not in stop)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if p]


def reading_level(text: str) -> str:
    s = sentences(text)
    if not s:
        return "empty"
    average = word_count(text) / len(s)
    if average < 8:
        return "easy"
    if average < 16:
        return "medium"
    return "hard"
