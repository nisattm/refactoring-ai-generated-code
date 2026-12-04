"""Business logic of module 11, branches (LIB-BR-01 to LIB-BR-05).

Relocation and arrival of transfers are in ``lms.branches.transfers``.
"""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import TRANSFER_IN_TRANSIT, Branch, Transfer
from lms.catalog.models import Copy
from lms.catalog.status import set_status
from lms.core.calendar import add_working_days
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.members.models import Member
from lms.reservations.models import ACTIVE_STATUSES, Reservation

_T = TypeVar("_T")
_COPY_WITHDRAWN = "withdrawn"  # the catalog module has no constant for this status


def create_branch(db: Session, now: datetime.datetime, actor: User, code: str, name: str, address: str) -> Branch:
    """LIB-BR-01. ``code`` is already upper case and valid."""
    if _exists(db, sa.select(Branch.id).where(Branch.code == code)):
        raise Conflict("A branch with this code already exists", details={"field": "code"})
    branch = Branch(code=code, name=name, address=address, is_active=True, created_at=now)
    db.add(branch)
    db.flush()
    _record_event(
        db, now, actor.id, "branch_created", "branch", branch.id, {"code": code, "name": name, "address": address}
    )
    return branch


def _exists(db: Session, stmt: sa.Select) -> bool:
    return db.scalar(stmt.limit(1)) is not None


def _record_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, object],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def get_or_404(db: Session, model: type[_T], entity_id: int, resource: str) -> _T:
    """Load ``model`` by primary key or raise ``404 NOT_FOUND`` naming ``resource``."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(
            f"{resource.capitalize()} {entity_id} does not exist", details={"resource": resource, "id": entity_id}
        )
    return entity


def get_branch_or_404(db: Session, branch_id: int) -> Branch:
    return get_or_404(db, Branch, branch_id, "branch")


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


def is_branch_in_use(db: Session, branch_id: int) -> bool:
    """LIB-BR-03."""
    if _exists(db, sa.select(Member.id).where(Member.home_branch_id == branch_id)):
        return True
    in_branch = sa.or_(Copy.home_branch_id == branch_id, Copy.current_branch_id == branch_id)
    if _exists(db, sa.select(Copy.id).where(Copy.status != _COPY_WITHDRAWN, in_branch)):
        return True
    pickup = sa.select(Reservation.id).where(
        Reservation.pickup_branch_id == branch_id, Reservation.status.in_(ACTIVE_STATUSES)
    )
    return _exists(db, pickup)


def update_branch(db: Session, now: datetime.datetime, actor: User, branch: Branch, fields: dict[str, object]) -> Branch:
    """LIB-BR-03. ``fields`` holds only the fields present in the request."""
    if fields.get("is_active") is False and branch.is_active and is_branch_in_use(db, branch.id):
        raise Conflict(
            "The branch is still used by copies, members or reservations",
            code="BRANCH_IN_USE",
            details={"id": branch.id},
        )
    diff = changes({k: getattr(branch, k) for k in fields}, fields)
    for name, value in fields.items():
        setattr(branch, name, value)
    if diff:
        _record_event(db, now, actor.id, "branch_updated", "branch", branch.id, diff)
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
    """LIB-BR-05: the copy becomes ``in_transfer`` and has no current branch until it arrives.

    Precondition: ``copy.current_branch_id`` is set (the copy is at a branch); it is the origin
    of the transfer.
    """
    transfer = _new_transfer(now, copy, to_branch_id, reason, holidays, reservation_id)
    set_status(copy, "in_transfer")
    copy.current_branch_id = None
    db.add(transfer)
    db.flush()
    _record_transfer_started(db, now, actor_user_id, transfer)
    return transfer


def _new_transfer(
    now: datetime.datetime,
    copy: Copy,
    to_branch_id: int,
    reason: str,
    holidays: Container[datetime.date],
    reservation_id: int | None,
) -> Transfer:
    assert copy.current_branch_id is not None
    started_on = now.date()
    return Transfer(
        copy_id=copy.id,
        from_branch_id=copy.current_branch_id,
        to_branch_id=to_branch_id,
        reason=reason,
        reservation_id=reservation_id,
        started_on=started_on,
        expected_on=add_working_days(started_on, 2, holidays),
        status=TRANSFER_IN_TRANSIT,
    )


def _record_transfer_started(
    db: Session, now: datetime.datetime, actor_user_id: int | None, transfer: Transfer
) -> None:
    _record_event(
        db,
        now,
        actor_user_id,
        "transfer_started",
        "transfer",
        transfer.id,
        {
            "copy_id": transfer.copy_id,
            "from_branch_id": transfer.from_branch_id,
            "to_branch_id": transfer.to_branch_id,
            "reason": transfer.reason,
            "reservation_id": transfer.reservation_id,
            "expected_on": transfer.expected_on.isoformat(),
        },
    )
