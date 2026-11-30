"""Shared helpers of the import stages: problem collection and field paths (LIB-IO-03)."""

from __future__ import annotations

from lms.core.text import normalize

MAX_PROBLEMS = 100


class Problems:
    """Collects at most ``MAX_PROBLEMS`` problems (LIB-IO-03)."""

    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []

    def add(self, field: str, problem: str) -> None:
        if len(self.items) < MAX_PROBLEMS:
            self.items.append({"field": field, "problem": problem})

    def __bool__(self) -> bool:
        return bool(self.items)


def field_path(name: str, index: int, field: str | None = None) -> str:
    """``books[2]`` or ``books[2].isbn``."""
    return f"{name}[{index}]" if field is None else f"{name}[{index}].{field}"


def normalize_optional(value: str | None) -> str | None:
    return normalize(value) if value is not None else None
