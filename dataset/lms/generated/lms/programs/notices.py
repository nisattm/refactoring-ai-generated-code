"""Notifications sent to the participants of a program, with their texts."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.notifications.service import notify_program
from lms.programs.models import Participation, Program


def notify(
    db: Session, now: datetime.datetime, participation: Participation, program: Program, kind: str, text: str
) -> None:
    """Notify the member of the participation about the program."""
    notify_program(db, now, participation.member_id, kind, text, program_id=program.id)


def completed_text(program: Program, books: int) -> str:
    return f'You completed the reading program "{program.name}" with {books} books.'


def level_reached_text(program: Program, level: str) -> str:
    return f'You reached the {level} level in the reading program "{program.name}".'


def cancelled_text(program: Program) -> str:
    return f'The reading program "{program.name}" was cancelled.'


def ending_text(program: Program) -> str:
    return f'The reading program "{program.name}" ends on {program.ends_on.isoformat()}.'
