"""Reservation endpoints (section 10.2)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from lms.api.common import IdPath, NowDep, SettingsDep, ensure_own_or_staff
from lms.auth.deps import CurrentPrincipal, Principal, StaffOnly
from lms.catalog.models import Book
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, NotFound, ValidationFailed
from lms.core.pagination import Page, PageDep, PageParams, paginate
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

OWN_RESOURCE = "reservations"


def _reservation_out(db: Session, reservation: Reservation) -> ReservationOut:
    return reservation_out(reservation, service.queue_position(db, reservation))


def _filtered(stmt: sa.Select[tuple[Reservation]], filters: Iterable[tuple[Any, Any]]) -> sa.Select[tuple[Reservation]]:
    """Apply ``column == value`` for every filter whose value was given."""
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def _page_out(db: Session, stmt: sa.Select[tuple[Reservation]], page: PageParams) -> Page[ReservationOut]:
    return paginate(db, stmt, page, lambda r: _reservation_out(db, r))


def _reserving_member_id(principal: Principal,requested: int | None) -> int:
    """The member a reservation is created for: members reserve for themselves, staff name the member."""
    user = principal.user
    if user.role == "member":
        if requested is not None:
            raise ValidationFailed.single("member_id", "a member reserves for themselves and must not send member_id")
        if user.member_id is None:
            raise Forbidden("The user has no member record")
        return user.member_id
    if requested is None:
        raise ValidationFailed.single("member_id", "member_id is required")
    return requested


@router.post("/reservations", response_model=ReservationOut, status_code=201)
def create_reservation(
    body: ReservationCreateIn, now: NowDep, settings: SettingsDep, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    member_id = _reserving_member_id(principal, body.member_id)
    reservation = service.create_reservation(
        db,
        now,
        principal.user,
        settings.holidays,
        member_id=member_id,
        book_id=body.book_id,
        pickup_branch_id=body.pickup_branch_id,
    )
    return _reservation_out(db, reservation)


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
    stmt = _filtered(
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
def process_expired(now: NowDep, settings: SettingsDep, db: SessionDep, staff: StaffOnly) -> ExpiredOut:
    return ExpiredOut(expired=service.process_expired(db, now, staff.user, settings.holidays))


@router.get("/reservations/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: IdPath, db: SessionDep, principal: CurrentPrincipal) -> ReservationOut:
    reservation = service.get_reservation_or_404(db, reservation_id)
    ensure_own_or_staff(principal, reservation.member_id, OWN_RESOURCE)
    return _reservation_out(db, reservation)


@router.get("/members/{member_id}/reservations", response_model=Page[ReservationOut])
def list_member_reservations(
    member_id: IdPath,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    book_id: Annotated[int | None, Query()] = None,
    pickup_branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[ReservationStatus | None, Query()] = None,
) -> Page[ReservationOut]:
    member = get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, OWN_RESOURCE)
    stmt = _filtered(
        sa.select(Reservation).where(Reservation.member_id == member.id).order_by(Reservation.id),
        (
            (Reservation.book_id, book_id),
            (Reservation.pickup_branch_id, pickup_branch_id),
            (Reservation.status, status),
        ),
    )
    return _page_out(db, stmt, page)


@router.get("/books/{book_id}/reservations", response_model=Page[ReservationOut])
def list_book_reservations(book_id: IdPath, db: SessionDep, _: StaffOnly, page: PageDep) -> Page[ReservationOut]:
    if db.get(Book, book_id) is None:
        raise NotFound(f"Book {book_id} does not exist", details={"resource": "book", "id": book_id})
    stmt = (
        sa.select(Reservation)
        .where(Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES))
        .order_by(Reservation.created_at, Reservation.id)
    )
    return _page_out(db, stmt, page)


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(
    reservation_id: IdPath, now: NowDep, settings: SettingsDep, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    reservation = service.get_reservation_or_404(db, reservation_id)
    ensure_own_or_staff(principal, reservation.member_id, OWN_RESOURCE)
    reason = "member_request" if principal.user.role == "member" else "staff_request"
    service.cancel_reservation(db, now, principal.user, settings.holidays, reservation, reason)
    return _reservation_out(db, reservation)
