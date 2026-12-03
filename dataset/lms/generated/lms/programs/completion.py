"""Totals, completion, levels and rewards of a participation (LIB-RDP-28 to LIB-RDP-32)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.money import ZERO, format_amount
from lms.fines import service as fines
from lms.fines.models import Fee
from lms.notifications.service import notify_program
from lms.programs import ranking
from lms.programs.auditing import log_participation
from lms.programs.models import BOOK_SOURCES, LEVELS, Entry, Participation, Program
from lms.programs.rules import REWARD_REASON


def recompute(db: Session, participation: Participation, program: Program) -> None:
    """LIB-RDP-29: ``points``, ``books`` and ``level`` from the entries; a completed participation stays at
    ``bronze`` or above."""
    db.flush()
    entries = list(db.scalars(sa.select(Entry).where(Entry.participation_id == participation.id)))
    participation.points = sum(e.points for e in entries)
    participation.books = len({e.book_id for e in entries if e.source in BOOK_SOURCES and e.book_id is not None})
    level = ranking.level_for(participation.books, program.goal_books)
    if participation.completed_at is not None and level == "none":
        level = "bronze"
    participation.level = level


def _reward(db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program) -> Decimal:
    """LIB-RDP-32: waive open, unpaid late fees in order while they fit into the rest of ``reward_waiver``."""
    left = program.reward_waiver
    waived = ZERO
    stmt = (
        sa.select(Fee)
        .where(Fee.member_id == participation.member_id, Fee.kind == "late_fee", Fee.status == "open")
        .order_by(Fee.created_on, Fee.id)
    )
    for fee in list(db.scalars(stmt)):
        if fee.paid_amount > ZERO or fee.amount > left:
            continue
        fines.waive_fee(db, now, actor, fee, REWARD_REASON)
        left -= fee.amount
        waived += fee.amount
    return waived


def _complete(db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program) -> None:
    """LIB-RDP-28."""
    last = db.scalar(
        sa.select(sa.func.max(Participation.completion_no)).where(Participation.program_id == program.id)
    )
    participation.status = "completed"
    participation.completed_at = now
    participation.completion_no = (last or 0) + 1
    participation.reward_waived = _reward(db, now, actor, participation, program)
    recompute(db, participation, program)
    participation.top_level = participation.level
    log_participation(
        db,
        now,
        actor.id,
        "program_completed",
        participation,
        {
            "program_id": program.id,
            "member_id": participation.member_id,
            "level": participation.level,
            "reward_waived": format_amount(participation.reward_waived),
        },
    )
    notify_program(
        db,
        now,
        participation.member_id,
        "program_completed",
        f'You completed the reading program "{program.name}" with {participation.books} books.',
        program_id=program.id,
    )


def _notify_levels(db: Session, now: datetime.datetime, participation: Participation, program: Program) -> None:
    """LIB-RDP-30: a message for every silver or gold level reached since ``top_level``."""
    old = ranking.level_index(participation.top_level)
    new = ranking.level_index(participation.level)
    for level in LEVELS[old + 1 : new + 1]:
        if level in ("silver", "gold"):
            notify_program(
                db,
                now,
                participation.member_id,
                "program_level_reached",
                f'You reached the {level} level in the reading program "{program.name}".',
                program_id=program.id,
            )
    if new > old:
        participation.top_level = participation.level


def settle(db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program) -> None:
    """Recompute the totals, then check completion (LIB-RDP-28) and higher levels (LIB-RDP-30)."""
    recompute(db, participation, program)
    if participation.completed_at is None:
        if participation.books >= program.goal_books:
            _complete(db, now, actor, participation, program)
        return
    _notify_levels(db, now, participation, program)
