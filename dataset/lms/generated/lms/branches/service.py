"""Business logic of module 11, branches (LIB-BR-01 to LIB-BR-05).

Relocation and arrival of transfers are in ``lms.branches.transfers``.
"""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import TRANSFER_STATUS_IN_TRANSIT, Branch, Transfer
from lms.catalog.models import Copy
from lms.catalog.status import set_status
from lms.core.calendar import add_working_days
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.members.models import Member
from lms.reservations.models import ACTIVE_STATUSES, Reservation

TRANSFER_WORKING_DAYS = 2


def entity_not_found(resource: str, entity_id: int, label: str) -> NotFound:
    """The ``404 NOT_FOUND`` error for a missing ``resource`` addressed by its own id."""
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def _record_branch_event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, branch_id: int, details: dict[str, object]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="branch",
        entity_id=branch_id,
        details=details,
    )


def _record_transfer_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    transfer_id: int,
    details: dict[str, object],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="transfer",
        entity_id=transfer_id,
        details=details,
    )


def create_branch(db: Session, now: datetime.datetime, actor: User, code: str, name: str, address: str) -> Branch:
    """LIB-BR-01. ``code`` is already upper case and valid."""
    if db.scalar(sa.select(Branch.id).where(Branch.code == code)) is not None:
        raise Conflict("A branch with this code already exists", details={"field": "code"})
    branch = Branch(code=code, name=name, address=address, is_active=True, created_at=now)
    db.add(branch)
    db.flush()
    _record_branch_event(
        db, now, actor.id, "branch_created", branch.id, {"code": code, "name": name, "address": address}
    )
    return branch


def get_branch_or_404(db: Session, branch_id: int) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise entity_not_found("branch", branch_id, "Branch")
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


def _has_members(db: Session, branch_id: int) -> bool:
    return db.scalar(sa.select(Member.id).where(Member.home_branch_id == branch_id).limit(1)) is not None


def _has_copies(db: Session, branch_id: int) -> bool:
    in_branch = sa.or_(Copy.home_branch_id == branch_id, Copy.current_branch_id == branch_id)
    return db.scalar(sa.select(Copy.id).where(Copy.status != "withdrawn", in_branch).limit(1)) is not None


def _has_active_reservations(db: Session, branch_id: int) -> bool:
    pickup = sa.select(Reservation.id).where(
        Reservation.pickup_branch_id == branch_id, Reservation.status.in_(ACTIVE_STATUSES)
    )
    return db.scalar(pickup.limit(1)) is not None


def is_branch_in_use(db: Session, branch_id: int) -> bool:
    """LIB-BR-03."""
    return any(check(db, branch_id) for check in (_has_members, _has_copies, _has_active_reservations))


def _check_can_deactivate(db: Session, branch: Branch, fields: dict[str, object]) -> None:
    """LIB-BR-03: an active branch that is still in use cannot be deactivated."""
    deactivating = fields.get("is_active") is False and branch.is_active
    if deactivating and is_branch_in_use(db, branch.id):
        raise Conflict(
            "The branch is still used by copies, members or reservations",
            code="BRANCH_IN_USE",
            details={"id": branch.id},
        )


def update_branch(db: Session, now: datetime.datetime, actor: User, branch: Branch, fields: dict[str, object]) -> Branch:
    """LIB-BR-03. ``fields`` holds only the fields present in the request."""
    _check_can_deactivate(db, branch, fields)
    diff = changes({k: getattr(branch, k) for k in fields}, fields)
    for name, value in fields.items():
        setattr(branch, name, value)
    if diff:
        _record_branch_event(db, now, actor.id, "branch_updated", branch.id, diff)
    return branch


def _current_branch_id(copy: Copy) -> int:
    """The branch a copy is at; a copy that can be transferred always has one."""
    if copy.current_branch_id is None:
        raise RuntimeError(f"Copy {copy.id} has no current branch and cannot start a transfer")
    return copy.current_branch_id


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
    from_branch_id = _current_branch_id(copy)
    started_on = now.date()
    transfer = Transfer(
        copy_id=copy.id,
        from_branch_id=from_branch_id,
        to_branch_id=to_branch_id,
        reason=reason,
        reservation_id=reservation_id,
        started_on=started_on,
        expected_on=add_working_days(started_on, TRANSFER_WORKING_DAYS, holidays),
        status=TRANSFER_STATUS_IN_TRANSIT,
    )
    set_status(copy, "in_transfer")
    copy.current_branch_id = None
    db.add(transfer)
    db.flush()
    _record_transfer_event(
        db,
        now,
        actor_user_id,
        "transfer_started",
        transfer.id,
        {
            "copy_id": copy.id,
            "from_branch_id": transfer.from_branch_id,
            "to_branch_id": to_branch_id,
            "reason": reason,
            "reservation_id": reservation_id,
            "expected_on": transfer.expected_on.isoformat(),
        },
    )
    return transfer
