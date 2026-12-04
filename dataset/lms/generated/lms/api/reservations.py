"""Reservation endpoints (section 10.2)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Query
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.api.common import MEMBER_ROLE, PositiveId, own_or_staff
from lms.api.deps import NowDep, SettingsDep
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.auth.models import User
from lms.catalog.service import get_book_or_404
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.pagination import Page, PageDep, paginate
from lms.members.service import get_member_or_404
from lms.reservations import service
from lms.reservations.models import ACTIVE_STATUSES, Reservation
from lms.reservations.schemas import (
    ExpiredOut,
    ReservationCreateIn,
    ReservationOut,
    ReservationStatus,
    reservation_out,
)

router = APIRouter(tags=["reservations"])

ReservationId = PositiveId
MemberId = PositiveId
BookId = PositiveId

MEMBER_REQUEST_REASON = "member_request"
STAFF_REQUEST_REASON = "staff_request"

_NOT_OWN_MESSAGE = "Only your own reservations can be accessed"


def _page_out(db: Session, stmt: sa.Select[tuple[Reservation]], page: PageDep) -> Page[ReservationOut]:
    return paginate(db, stmt, page, lambda r: reservation_out(r, service.queue_position(db, r)))


def _apply_filters(
    stmt: sa.Select[tuple[Reservation]], filters: Iterable[tuple[InstrumentedAttribute[Any], object]]
) -> sa.Select[tuple[Reservation]]:
    """Restrict `stmt` by every `(column, value)` filter whose value was given."""
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def _resolve_member_id(user: User, body: ReservationCreateIn) -> int:
    """The member a reservation is made for: members reserve for themselves, staff name the member."""
    if user.role == MEMBER_ROLE:
        if body.member_id is not None:
            raise ValidationFailed.single("member_id", "a member reserves for themselves and must not send member_id")
        if user.member_id is None:
            raise Forbidden("The user has no member record")
        return user.member_id
    if body.member_id is None:
        raise ValidationFailed.single("member_id", "member_id is required")
    return body.member_id


@router.post("/reservations", response_model=ReservationOut, status_code=201)
def create_reservation(
    body: ReservationCreateIn, settings: SettingsDep, now: NowDep, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    user = principal.user
    member_id = _resolve_member_id(user, body)
    reservation = service.create_reservation(
        db,
        now,
        user,
        settings.holidays,
        member_id=member_id,
        book_id=body.book_id,
        pickup_branch_id=body.pickup_branch_id,
    )
    return reservation_out(reservation, service.queue_position(db, reservation))


@router.get("/reservations", response_model=Page[ReservationOut])
def list_reservations(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    member_id: Annotated[int | None, Query()] = None,
    book_id: Annotated[int | None, Query()] = None,
    pickup_branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[ReservationStatus | None, Query()] = None,
) -> Page[ReservationOut]:
    stmt = _apply_filters(
        sa.select(Reservation).order_by(Reservation.id),
        (
            (Reservation.member_id, member_id),
            (Reservation.book_id, book_id),
            (Reservation.pickup_branch_id, pickup_branch_id),
            (Reservation.status, status),
        ),
    )
    return _page_out(db, stmt, page)


@router.post("/reservations/process-expired", response_model=ExpiredOut)
def process_expired(settings: SettingsDep, now: NowDep, db: SessionDep, staff: StaffOnly) -> ExpiredOut:
    return ExpiredOut(expired=service.process_expired(db, now, staff.user, settings.holidays))


@router.get("/reservations/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: ReservationId, db: SessionDep, principal: CurrentPrincipal) -> ReservationOut:
    reservation = service.get_reservation_or_404(db, reservation_id)
    own_or_staff(principal, reservation.member_id, _NOT_OWN_MESSAGE)
    return reservation_out(reservation, service.queue_position(db, reservation))


@router.get("/members/{member_id}/reservations", response_model=Page[ReservationOut])
def list_member_reservations(
    member_id: MemberId,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    book_id: Annotated[int | None, Query()] = None,
    pickup_branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[ReservationStatus | None, Query()] = None,
) -> Page[ReservationOut]:
    member = get_member_or_404(db, member_id)
    own_or_staff(principal, member.id, _NOT_OWN_MESSAGE)
    stmt = _apply_filters(
        sa.select(Reservation).where(Reservation.member_id == member.id).order_by(Reservation.id),
        (
            (Reservation.book_id, book_id),
            (Reservation.pickup_branch_id, pickup_branch_id),
            (Reservation.status, status),
        ),
    )
    return _page_out(db, stmt, page)


@router.get("/books/{book_id}/reservations", response_model=Page[ReservationOut])
def list_book_reservations(book_id: BookId, db: SessionDep, _: StaffOnly, page: PageDep) -> Page[ReservationOut]:
    get_book_or_404(db, book_id)
    stmt = (
        sa.select(Reservation)
        .where(Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES))
        .order_by(Reservation.created_at, Reservation.id)
    )
    return _page_out(db, stmt, page)


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(
    reservation_id: ReservationId, settings: SettingsDep, now: NowDep, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    reservation = service.get_reservation_or_404(db, reservation_id)
    own_or_staff(principal, reservation.member_id, _NOT_OWN_MESSAGE)
    reason = MEMBER_REQUEST_REASON if principal.user.role == MEMBER_ROLE else STAFF_REQUEST_REASON
    service.cancel_reservation(db, now, principal.user, settings.holidays, reservation, reason)
    return reservation_out(reservation, service.queue_position(db, reservation))
