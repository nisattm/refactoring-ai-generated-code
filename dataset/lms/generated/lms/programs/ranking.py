"""Levels and ranks: the level a number of books earns, and the order of the participations of a program."""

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

#: The levels with the multiple of the goal that earns them, highest first.
_LEVEL_FACTORS = ((LEVEL_GOLD, GOLD_FACTOR), (LEVEL_SILVER, SILVER_FACTOR), (LEVEL_BRONZE, 1))


def level_for(books: int, goal_books: int) -> str:
    """The level by the number of books: bronze at the goal, silver and gold at multiples of it."""
    for level, factor in _LEVEL_FACTORS:
        if books >= factor * goal_books:
            return level
    return LEVEL_NONE


def level_index(level: str) -> int:
    return LEVELS.index(level)


def _key(p: Participation) -> tuple[int, bool, datetime.datetime, datetime.datetime, int]:
    """The sort key of the ranking, in plain words: more points come first. With equal points, a completed
    participation comes before one that is not, and among completed ones the earliest completion comes first. Then
    the earlier ``joined_at`` and the lower ``id`` win."""
    return (
        -p.points,
        p.completed_at is None,
        p.completed_at if p.completed_at is not None else p.joined_at,
        p.joined_at,
        p.id,
    )


def counted(db: Session, program_id: int) -> list[Participation]:
    """The ``active`` and ``completed`` participations of a program."""
    stmt = sa.select(Participation).where(
        Participation.program_id == program_id, Participation.status.in_(COUNTED_STATUSES)
    )
    return list(db.scalars(stmt))


def ranked(db: Session, program_id: int) -> list[Participation]:
    """The counted participations with points, in rank order. The ordering stays in Python because the key depends
    on whether a participation is completed."""
    stmt = sa.select(Participation).where(
        Participation.program_id == program_id,
        Participation.status.in_(COUNTED_STATUSES),
        Participation.points > 0,
    )
    return sorted(db.scalars(stmt), key=_key)


def ranks(db: Session, program_id: int) -> dict[int, int]:
    """``{participation id: rank}`` for the ranked participations. This is one query: a caller that needs the ranks
    of several participations of one program should keep the result."""
    return {p.id: position for position, p in enumerate(ranked(db, program_id), start=1)}


def order_all(db: Session, program_id: int, status: str | None) -> tuple[list[Participation], dict[int, int]]:
    """The ranked participations first, then the others by ``joined_at``; with the ranks. ``status`` limits the
    participations that are listed, not the ranking."""
    rank_of = ranks(db, program_id)
    stmt = sa.select(Participation).where(Participation.program_id == program_id)
    if status is not None:
        stmt = stmt.where(Participation.status == status)
    items = list(db.scalars(stmt))
    items.sort(key=lambda p: (0, rank_of[p.id]) if p.id in rank_of else (1, p.joined_at, p.id))
    return items, rank_of
