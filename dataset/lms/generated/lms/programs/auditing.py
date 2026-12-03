"""Audit log entries of module 26."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.programs.models import Participation, Program


def log_program(
    db: Session, now: datetime.datetime, actor: User, event: str, program: Program, details: dict[str, Any]
) -> None:
    record(
        db, at=now, event=event, actor_user_id=actor.id, entity_type="program", entity_id=program.id, details=details
    )


def log_participation(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    participation: Participation,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="program_participation",
        entity_id=participation.id,
        details=details,
    )


def log_entry(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entry_id: int,
    program: Program,
    participation: Participation,
    *,
    book_id: int | None,
    points: int,
) -> None:
    """``program_entry_added`` and ``program_entry_removed`` (LIB-RDP-19, LIB-RDP-20)."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="program_entry",
        entity_id=entry_id,
        details={
            "program_id": program.id,
            "participation_id": participation.id,
            "member_id": participation.member_id,
            "book_id": book_id,
            "points": points,
        },
    )
