"""Release procedure (LIB-RES-08, LIB-RES-09) that other modules call when a copy becomes free."""

from __future__ import annotations

import datetime
from collections.abc import Container

from sqlalchemy.orm import Session

from lms.branches.service import start_transfer
from lms.catalog.models import Copy
from lms.catalog.status import set_status
from lms.core.calendar import add_working_days
from lms.courses.placement import place_on_release
from lms.reservations.events import emit
from lms.reservations.models import Reservation
from lms.reservations.queries import first_waiting

HOLD_WORKING_DAYS = 3


def make_ready(
    db: Session,
    now: datetime.datetime,
    reservation: Reservation,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """LIB-RES-09: the copy is held at its current branch for the reservation."""
    today = now.date()
    reservation.status = "ready"
    reservation.copy_id = copy.id
    reservation.ready_on = today
    reservation.hold_until = add_working_days(today, HOLD_WORKING_DAYS, holidays)
    set_status(copy, "on_hold")
    emit(
        db,
        now,
        "reservation_ready",
        reservation,
        actor_user_id,
        ready_on=today.isoformat(),
        hold_until=reservation.hold_until.isoformat(),
    )


def _send_to_pickup_branch(
    db: Session,
    now: datetime.datetime,
    reservation: Reservation,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    reservation.status = "in_transit"
    reservation.copy_id = copy.id
    start_transfer(db, now, actor_user_id, copy, reservation.pickup_branch_id, "reservation", holidays, reservation.id)
    emit(db, now, "reservation_in_transit", reservation, actor_user_id)


def _return_to_shelf(
    db: Session,
    now: datetime.datetime,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """No reservation takes the copy: it stays available at home or travels back home."""
    if copy.current_branch_id != copy.home_branch_id:
        start_transfer(db, now, actor_user_id, copy, copy.home_branch_id, "return_home", holidays)
    elif copy.status != "available":
        set_status(copy, "available")


def release_copy(
    db: Session,
    copy: Copy,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor_user_id: int | None = None,
    *,
    course_reserves: bool = True,
) -> None:
    """LIB-RES-08: a copy became free; the first waiting reservation of its book takes it. Course reserves come
    first (LIB-CRS-22), except for a copy that LIB-CRS-06, LIB-CRS-16 or LIB-CRS-21 take off reserve."""
    if course_reserves and place_on_release(db, copy, now, actor_user_id):
        return
    # LIB-PRE-07: a fragile copy is not given to a reservation.
    reservation = None if copy.condition == "fragile" else first_waiting(db, copy.book_id)
    if reservation is None:
        _return_to_shelf(db, now, copy, holidays, actor_user_id)
    elif reservation.pickup_branch_id == copy.current_branch_id:
        make_ready(db, now, reservation, copy, holidays, actor_user_id)
    else:
        _send_to_pickup_branch(db, now, reservation, copy, holidays, actor_user_id)
