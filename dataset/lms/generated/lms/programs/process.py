"""Closing ended programs and ending reminders (LIB-RDP-05, LIB-RDP-35)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.notifications.service import notify_program
from lms.programs import common
from lms.programs.models import (
    PARTICIPATION_ACTIVE,
    PARTICIPATION_COMPLETED,
    PROGRAM_CLOSED,
    PROGRAM_PUBLISHED,
    Participation,
    Program,
)
from lms.programs.rules import REMINDER_DAYS
from lms.programs.schemas import ProcessOut


def _close_ended(db: Session, now: datetime.datetime, today: datetime.date) -> tuple[int, int, int]:
    """Close the published programs that ended before ``today``.

    Returns ``(closed, participants completed, participants not completed)``."""
    ended = db.scalars(
        sa.select(Program).where(Program.status == PROGRAM_PUBLISHED, Program.ends_on < today).order_by(Program.id)
    ).all()
    for program in ended:
        program.status = PROGRAM_CLOSED
        program.closed_at = now
    completed = not_completed = 0
    if ended:
        rows = db.execute(
            sa.select(Participation.status, sa.func.count())
            .where(
                Participation.program_id.in_([program.id for program in ended]),
                Participation.status.in_((PARTICIPATION_COMPLETED, PARTICIPATION_ACTIVE)),
            )
            .group_by(Participation.status)
        ).all()
        by_status = dict(rows)
        completed = by_status.get(PARTICIPATION_COMPLETED, 0)
        not_completed = by_status.get(PARTICIPATION_ACTIVE, 0)
    return len(ended), completed, not_completed


def _send_reminders(db: Session, now: datetime.datetime, today: datetime.date) -> int:
    """Remind the active participants of the programs that end in ``REMINDER_DAYS`` days; returns the count."""
    reminders = 0
    ending = db.scalars(
        sa.select(Program)
        .where(
            Program.status == PROGRAM_PUBLISHED,
            Program.ends_on == today + datetime.timedelta(days=REMINDER_DAYS),
        )
        .order_by(Program.id)
    ).all()
    for program in ending:
        due = db.scalars(
            sa.select(Participation)
            .where(
                Participation.program_id == program.id,
                Participation.status == PARTICIPATION_ACTIVE,
                Participation.reminded_at.is_(None),
            )
            .order_by(Participation.id)
        ).all()
        for participation in due:
            participation.reminded_at = now
            notify_program(
                db,
                now,
                participation.member_id,
                "program_ending",
                f'The reading program "{program.name}" ends on {program.ends_on.isoformat()}.',
                program_id=program.id,
            )
            reminders += 1
    return reminders


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessOut:
    today = now.date()
    closed, completed, not_completed = _close_ended(db, now, today)
    reminders = _send_reminders(db, now, today)
    result = ProcessOut(
        closed=closed,
        participants_completed=completed,
        participants_not_completed=not_completed,
        reminders=reminders,
    )
    common.audit(db, now, actor.id, "programs_processed", "program", None, result.model_dump())
    return result
