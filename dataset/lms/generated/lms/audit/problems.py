"""Collection of import problems and their field paths (LIB-IO-03)."""

from __future__ import annotations

from typing import Any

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


def record_path(name: str, index: int, field: str | None = None) -> str:
    """``books[3]`` or ``books[3].isbn``."""
    return f"{name}[{index}]" if field is None else f"{name}[{index}].{field}"


def error_field(name: str, index: int, loc: tuple[Any, ...]) -> str:
    """Field path of a pydantic error location inside record ``index`` of list ``name``."""
    return record_path(name, index, ".".join(str(part) for part in loc) or None)
