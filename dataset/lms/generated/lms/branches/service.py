"""Business logic of module 11, branches (LIB-BR-01 to LIB-BR-05).

Relocation and arrival of transfers are in ``lms.branches.transfers``.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.usage import branch_in_use as branch_has_access_use
from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import TRANSFER_IN_TRANSIT, Branch, Transfer
from lms.catalog.models import Copy
from lms.catalog.status import set_status
from lms.core.calendar import add_working_days
from lms.core.errors import Conflict, NotFound, reference_not_found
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

TRANSFER_WORKING_DAYS = 2


def _record_branch(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    branch: Branch,
    details: dict[str, object],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="branch",
        entity_id=branch.id,
        details=details,
    )


def create_branch(db: Session, now: datetime.datetime, actor: User, code: str, name: str, address: str) -> Branch:
    """LIB-BR-01. ``code`` is already upper case and valid."""
    if db.scalar(sa.select(Branch.id).where(Branch.code == code)) is not None:
        raise Conflict("A branch with this code already exists", details={"field": "code"})
    branch = Branch(code=code, name=name, address=address, is_active=True, created_at=now)
    db.add(branch)
    db.flush()
    _record_branch(db, now, actor, "branch_created", branch, {"code": code, "name": name, "address": address})
    return branch


def get_branch_or_404(db: Session, branch_id: int) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise NotFound(f"Branch {branch_id} does not exist", details={"resource": "branch", "id": branch_id})
    return branch


def require_active_branch(db: Session, field: str, branch_id: int) -> Branch:
    """A branch referenced from a request: ``404 NOT_FOUND`` if missing (LIB-COM-29),
    ``409 BRANCH_INACTIVE`` if inactive (LIB-BR-04)."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found(field, branch_id)
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch_id}
        )
    return branch


def _exists(db: Session, stmt: sa.Select[tuple[int]]) -> bool:
    return db.scalar(stmt.limit(1)) is not None


# Checks on this module's neighbours' tables: (db, branch_id, now) -> bool.


def _has_members(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    return _exists(db, sa.select(Member.id).where(Member.home_branch_id == branch_id))


def _has_copies(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    in_branch = sa.or_(Copy.home_branch_id == branch_id, Copy.current_branch_id == branch_id)
    return _exists(db, sa.select(Copy.id).where(Copy.status != "withdrawn", in_branch))


def _has_pickup_reservations(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    return _exists(
        db,
        sa.select(Reservation.id).where(
            Reservation.pickup_branch_id == branch_id, Reservation.status.in_(ACTIVE_STATUSES)
        ),
    )


def _has_active_rooms(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    return _exists(db, sa.select(Room.id).where(Room.branch_id == branch_id, Room.is_active.is_(True)))


def _has_open_room_bookings(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    return _exists(
        db,
        sa.select(RoomBooking.id)
        .join(Room, Room.id == RoomBooking.room_id)
        .where(Room.branch_id == branch_id, RoomBooking.status.in_(("booked", "checked_in"))),
    )


def _has_ill_receipts(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-ILL-33."""
    return _exists(
        db,
        sa.select(IllRequest.id).where(
            IllRequest.pickup_branch_id == branch_id, IllRequest.status.in_(("received", "on_loan"))
        ),
    )


def _has_equipment(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    return _exists(
        db,
        sa.select(EquipmentItem.id).where(
            EquipmentItem.branch_id == branch_id, EquipmentItem.status.not_in(("retired", "lost"))
        ),
    )


def _has_staff(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-STF-47."""
    return _exists(db, sa.select(StaffProfile.id).where(StaffProfile.home_branch_id == branch_id))


def _has_upcoming_shifts(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    return _exists(
        db,
        sa.select(Shift.id).where(
            Shift.branch_id == branch_id, Shift.status.in_(("planned", "completed")), Shift.date > now.date()
        ),
    )


# Checks that delegate to the ``usage`` helpers of other modules.


def _has_open_events(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-EVT-42."""
    return bool(branch_has_open_events(db, branch_id, now))


def _has_open_courses(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-CRS-41."""
    return bool(branch_has_open_courses(db, branch_id))


def _has_open_donations(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-DON-36."""
    return bool(branch_has_open_donations(db, branch_id))


def _has_open_suggestions(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-SUG-47."""
    return bool(branch_has_open_suggestions(db, branch_id))


def _has_open_programs(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-RDP-40."""
    return bool(branch_has_open_programs(db, branch_id))


def _has_open_messages(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-MSG-34."""
    return bool(branch_has_open_messages(db, branch_id, now))


def _has_access_use(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-ACC-40."""
    return bool(branch_has_access_use(db, branch_id, now.date()))


def _has_printers(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-PRT-37."""
    return bool(branch_has_printers(db, branch_id))


_CHECKS: tuple[Callable[[Session, int, datetime.datetime], bool], ...] = (
    _has_members,
    _has_copies,
    _has_pickup_reservations,
    _has_active_rooms,
    _has_open_room_bookings,
    _has_ill_receipts,
    _has_equipment,
    _has_staff,
    _has_upcoming_shifts,
    _has_open_events,
    _has_open_courses,
    _has_open_donations,
    _has_open_suggestions,
    _has_open_programs,
    _has_open_messages,
    _has_access_use,
    _has_printers,
)


def is_branch_in_use(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """LIB-BR-03, LIB-ROOM-39, LIB-EQ-36, LIB-STF-47, LIB-EVT-42."""
    return any(check(db, branch_id, now) for check in _CHECKS)


def update_branch(db: Session, now: datetime.datetime, actor: User, branch: Branch, fields: dict[str, object]) -> Branch:
    """LIB-BR-03. ``fields`` holds only the fields present in the request."""
    if fields.get("is_active") is False and branch.is_active and is_branch_in_use(db, branch.id, now):
        raise Conflict(
            "The branch is still used by copies, members or reservations",
            code="BRANCH_IN_USE",
            details={"id": branch.id},
        )
    diff = changes({k: getattr(branch, k) for k in fields}, fields)
    for name, value in fields.items():
        setattr(branch, name, value)
    if diff:
        _record_branch(db, now, actor, "branch_updated", branch, diff)
    return branch


def start_transfer(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    copy: Copy,
    to_branch_id: int,
    reason: str,
    holidays: Container[datetime.date],
    reservation_id: int | None = None,
) -> Transfer:
    """LIB-BR-05: the copy becomes ``in_transfer`` and has no current branch until it arrives."""
    assert copy.current_branch_id is not None
    started_on = now.date()
    transfer = Transfer(
        copy_id=copy.id,
        from_branch_id=copy.current_branch_id,
        to_branch_id=to_branch_id,
        reason=reason,
        reservation_id=reservation_id,
        started_on=started_on,
        expected_on=add_working_days(started_on, TRANSFER_WORKING_DAYS, holidays),
        status=TRANSFER_IN_TRANSIT,
    )
    set_status(copy, "in_transfer")
    copy.current_branch_id = None
    db.add(transfer)
    db.flush()
    record(
        db,
        at=now,
        event="transfer_started",
        actor_user_id=actor_user_id,
        entity_type="transfer",
        entity_id=transfer.id,
        details={
            "copy_id": copy.id,
            "from_branch_id": transfer.from_branch_id,
            "to_branch_id": to_branch_id,
            "reason": reason,
            "reservation_id": reservation_id,
            "expected_on": transfer.expected_on.isoformat(),
        },
    )
    return transfer
