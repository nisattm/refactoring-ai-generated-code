"""Whether a branch is still referenced by other modules (LIB-BR-03).

A branch can only be deactivated when nothing of the other modules depends on it any more.
"""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.usage import branch_in_use as branch_has_access_use
from lms.catalog.models import Copy
from lms.courses.usage import branch_has_open_courses
from lms.donations.usage import branch_has_open_donations
from lms.equipment.models import EquipmentItem
from lms.events.queries import branch_has_open_events
from lms.ill.models import IllRequest
from lms.members.models import Member
from lms.messaging.usage import branch_has_open_items as branch_has_open_messages
from lms.printing.usage import branch_has_printers
from lms.programs.usage import branch_has_open_programs
from lms.reservations.models import ACTIVE_STATUSES, Reservation
from lms.rooms.models import Room, RoomBooking
from lms.staff.models import Shift, StaffProfile
from lms.suggestions.usage import branch_has_open as branch_has_open_suggestions


def _exists(db: Session, stmt: sa.Select) -> bool:
    return db.scalar(stmt.limit(1)) is not None


def _used_by_own_records(db: Session, branch_id: int, today: datetime.date) -> bool:
    """Members, copies, reservations, rooms, interlibrary loans, equipment and staff."""
    in_branch = sa.or_(Copy.home_branch_id == branch_id, Copy.current_branch_id == branch_id)
    checks = (
        sa.select(Member.id).where(Member.home_branch_id == branch_id),
        sa.select(Copy.id).where(Copy.status != "withdrawn", in_branch),
        sa.select(Reservation.id).where(
            Reservation.pickup_branch_id == branch_id, Reservation.status.in_(ACTIVE_STATUSES)
        ),
        sa.select(Room.id).where(Room.branch_id == branch_id, Room.is_active.is_(True)),
        sa.select(RoomBooking.id)
        .join(Room, Room.id == RoomBooking.room_id)
        .where(Room.branch_id == branch_id, RoomBooking.status.in_(("booked", "checked_in"))),
        # LIB-ILL-33
        sa.select(IllRequest.id).where(
            IllRequest.pickup_branch_id == branch_id, IllRequest.status.in_(("received", "on_loan"))
        ),
        sa.select(EquipmentItem.id).where(
            EquipmentItem.branch_id == branch_id, EquipmentItem.status.not_in(("retired", "lost"))
        ),
        # LIB-STF-47
        sa.select(StaffProfile.id).where(StaffProfile.home_branch_id == branch_id),
        sa.select(Shift.id).where(
            Shift.branch_id == branch_id, Shift.status.in_(("planned", "completed")), Shift.date > today
        ),
    )
    return any(_exists(db, stmt) for stmt in checks)


def is_branch_in_use(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-BR-03, LIB-ROOM-39, LIB-EQ-36, LIB-STF-47, LIB-EVT-42."""
    today = now.date()
    return bool(
        _used_by_own_records(db, branch_id, today)
        or branch_has_open_events(db, branch_id, now)  # LIB-EVT-42
        or branch_has_open_courses(db, branch_id)  # LIB-CRS-41
        or branch_has_open_donations(db, branch_id)  # LIB-DON-36
        or branch_has_open_suggestions(db, branch_id)  # LIB-SUG-47
        or branch_has_open_programs(db, branch_id)  # LIB-RDP-40
        or branch_has_open_messages(db, branch_id, now)  # LIB-MSG-34
        or branch_has_access_use(db, branch_id, today)  # LIB-ACC-40
        or branch_has_printers(db, branch_id)  # LIB-PRT-37
    )
