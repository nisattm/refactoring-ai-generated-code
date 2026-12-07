"""Request and response schemas of module 6 (section 10)."""

from __future__ import annotations

import datetime
from typing import Literal

from pydantic import BaseModel, StrictInt

from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.reservations.models import Reservation

ReservationStatus = Literal["waiting", "in_transit", "ready", "fulfilled", "cancelled", "expired"]


class ReservationCreateIn(RequestModel):
    book_id: StrictInt
    pickup_branch_id: StrictInt
    member_id: StrictInt | None = None


class ReservationOut(BaseModel):
    id: int
    book_id: int
    member_id: int
    pickup_branch_id: int
    status: str
    created_at: str
    copy_id: int | None
    ready_on: str | None
    hold_until: str | None
    closed_at: str | None
    cancel_reason: str | None
    queue_position: int | None


class ExpiredOut(BaseModel):
    expired: int


def _format_optional(value: datetime.date | None) -> str | None:
    """Format an optional date as ``YYYY-MM-DD`` or an optional date-time in local time with offset."""
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return format_datetime(value)
    return value.isoformat()


def reservation_out(reservation: Reservation, queue_position: int | None) -> ReservationOut:
    return ReservationOut(
        id=reservation.id,
        book_id=reservation.book_id,
        member_id=reservation.member_id,
        pickup_branch_id=reservation.pickup_branch_id,
        status=reservation.status,
        created_at=format_datetime(reservation.created_at),
        copy_id=reservation.copy_id,
        ready_on=_format_optional(reservation.ready_on),
        hold_until=_format_optional(reservation.hold_until),
        closed_at=_format_optional(reservation.closed_at),
        cancel_reason=reservation.cancel_reason,
        queue_position=queue_position,
    )
