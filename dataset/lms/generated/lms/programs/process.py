"""The daily processing of the programs: closing programs that have ended and sending ending reminders."""

from __future__ import annotations

import datetime
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.programs import notices
from lms.programs.common import record_event
from lms.programs.models import ACTIVE, CLOSED, COMPLETED, PUBLISHED, Participation, Program
from lms.programs.rules import REMINDER_DAYS
from lms.programs.schemas import ProgramsProcessOut


class _Closed(NamedTuple):
    programs: int
    completed: int
    not_completed: int


def _close_ended(db: Session, now: datetime.datetime, today: datetime.date) -> _Closed:
    """Close the published programs whose end date has passed. Count their completed participations and those that
    are still active (not completed)."""
    ended = db.scalars(
        sa.select(Program).where(Program.status == PUBLISHED, Program.ends_on < today).order_by(Program.id)
    ).all()
    for program in ended:
        program.status = CLOSED
        program.closed_at = now
    by_status: dict[str, int] = {}
    if ended:
        rows = db.execute(
            sa.select(Participation.status, sa.func.count())
            .where(
                Participation.program_id.in_([program.id for program in ended]),
                Participation.status.in_((COMPLETED, ACTIVE)),
            )
            .group_by(Participation.status)
        ).all()
        by_status = {status: n for status, n in rows}
    return _Closed(len(ended), by_status.get(COMPLETED, 0), by_status.get(ACTIVE, 0))


def _send_reminders(db: Session, now: datetime.datetime, today: datetime.date) -> int:
    """Remind the active participants, once, of programs that end in ``REMINDER_DAYS`` days. Return how many were
    reminded."""
    due = db.execute(
        sa.select(Participation, Program)
        .join(Program, Program.id == Participation.program_id)
        .where(
            Program.status == PUBLISHED,
            Program.ends_on == today + datetime.timedelta(days=REMINDER_DAYS),
            Participation.status == ACTIVE,
            Participation.reminded_at.is_(None),
        )
        .order_by(Program.id, Participation.id)
    ).all()
    for participation, program in due:
        participation.reminded_at = now
        notices.notify(db, now, participation, program, "program_ending", notices.ending_text(program))
    return len(due)


def process(db: Session, now: datetime.datetime, actor: User) -> ProgramsProcessOut:
    """Close the ended programs first, then send the reminders; the result is audited."""
    today = now.date()
    closed = _close_ended(db, now, today)
    reminders = _send_reminders(db, now, today)
    result = ProgramsProcessOut(
        closed=closed.programs,
        participants_completed=closed.completed,
        participants_not_completed=closed.not_completed,
        reminders=reminders,
    )
    record_event(db, now, actor.id, "programs_processed", "program", None, result.model_dump())
    return result
