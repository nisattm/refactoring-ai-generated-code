"""Levels and ranks of the participations of a program."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.programs.models import (
    COUNTED_STATUSES,
    LEVEL_BRONZE,
    LEVEL_GOLD,
    LEVEL_NONE,
    LEVEL_SILVER,
    LEVELS,
    Participation,
)
from lms.programs.rules import GOLD_FACTOR, SILVER_FACTOR

# Levels from the highest down, with the number of goals of books each one needs.
_LEVEL_STEPS = ((GOLD_FACTOR, LEVEL_GOLD), (SILVER_FACTOR, LEVEL_SILVER), (1, LEVEL_BRONZE))


def level_for(books: int, goal_books: int) -> str:
    """The level by the number of books: bronze at the goal, silver and gold at the multiples of it."""
    for factor, level in _LEVEL_STEPS:
        if books >= factor * goal_books:
            return level
    return LEVEL_NONE


def level_index(level: str) -> int:
    return LEVELS.index(level)


def _key(p: Participation) -> tuple[int, bool, datetime.datetime, datetime.datetime, int]:
    """Sort key of the ranking.

    More points come first. With equal points, a completed participation comes before one that is not
    completed, and the earlier completion comes first. After that the earlier ``joined_at`` and the lower
    ``id`` decide.
    """
    return (
        -p.points,
        p.completed_at is None,
        p.completed_at if p.completed_at is not None else p.joined_at,
        p.joined_at,
        p.id,
    )


def _counted_stmt(program_id: int) -> sa.Select[tuple[Participation]]:
    return sa.select(Participation).where(
        Participation.program_id == program_id, Participation.status.in_(COUNTED_STATUSES)
    )


def counted(db: Session, program_id: int) -> list[Participation]:
    """The ``active`` and ``completed`` participations of a program."""
    return list(db.scalars(_counted_stmt(program_id)))


def ranked(db: Session, program_id: int) -> list[Participation]:
    """The participations with points, in rank order."""
    return sorted(db.scalars(_counted_stmt(program_id).where(Participation.points > 0)), key=_key)


def ranks(db: Session, program_id: int) -> dict[int, int]:
    """``{participation id: rank}`` for the ranked participations."""
    return {p.id: position for position, p in enumerate(ranked(db, program_id), start=1)}


def order_all(db: Session, program_id: int, status: str | None) -> tuple[list[Participation], dict[int, int]]:
    """Ranked participations first, then the others by ``joined_at``; with the ranks."""
    rank_of = ranks(db, program_id)
    stmt = sa.select(Participation).where(Participation.program_id == program_id)
    if status is not None:
        stmt = stmt.where(Participation.status == status)
    items = list(db.scalars(stmt))
    items.sort(key=lambda p: (0, rank_of[p.id]) if p.id in rank_of else (1, p.joined_at, p.id))
    return items, rank_of
