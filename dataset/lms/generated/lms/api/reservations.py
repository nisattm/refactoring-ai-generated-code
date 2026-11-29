"""Reservation endpoints (section 10.2)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import PathId, ensure_own_or_staff, now_of, settings_of
from lms.auth.deps import CurrentPrincipal, Principal, StaffOnly
from lms.catalog import service as catalog
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, ValidationFailed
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

_OWN_RESERVATIONS_ONLY = "Only your own reservations can be accessed"

MEMBER_CANCEL_REASON = "member_request"
STAFF_CANCEL_REASON = "staff_request"


def _reservation_response(db: Session, reservation: Reservation) -> ReservationOut:
    return reservation_out(reservation, service.queue_position(db, reservation))


def _page_out(db: Session, stmt: sa.Select[tuple[Reservation]], page: PageParams) -> Page[ReservationOut]:
    return paginate(db, stmt, page, lambda r: _reservation_response(db, r))


def _reserving_member_id(principal: Principal, body: ReservationCreateIn) -> int:
    """The member a reservation is made for.

    A member reserves for themselves and must not name a member; staff must name one.
    """
    user = principal.user
    if user.role == "member":
        if body.member_id is not None:
            raise ValidationFailed.single("member_id", "a member reserves for themselves and must not send member_id")
        if user.member_id is None:
            raise Forbidden("The user has no member record")
        return user.member_id
    if body.member_id is None:
        raise ValidationFailed.single("member_id", "member_id is required")
    return body.member_id


def _reservation_list_stmt(
    *,
    member_id: int | None = None,
    book_id: int | None = None,
    pickup_branch_id: int | None = None,
    status: str | None = None,
) -> sa.Select[tuple[Reservation]]:
    """Reservations ordered by id, narrowed by the filters that are given."""
    stmt = sa.select(Reservation).order_by(Reservation.id)
    for column, value in (
        (Reservation.member_id, member_id),
        (Reservation.book_id, book_id),
        (Reservation.pickup_branch_id, pickup_branch_id),
        (Reservation.status, status),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def _book_queue_stmt(book_id: int) -> sa.Select[tuple[Reservation]]:
    """The active reservations of a book in queue order."""
    return (
        sa.select(Reservation)
        .where(Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES))
        .order_by(Reservation.created_at, Reservation.id)
    )


def _cancel_reason(principal: Principal) -> str:
    return MEMBER_CANCEL_REASON if principal.user.role == "member" else STAFF_CANCEL_REASON


@router.post("/reservations", response_model=ReservationOut, status_code=201)
def create_reservation(
    body: ReservationCreateIn, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    member_id = _reserving_member_id(principal, body)
    now = now_of(request)
    reservation = service.create_reservation(
        db,
        now,
        principal.user,
        settings_of(request).holidays,
        member_id=member_id,
        book_id=body.book_id,
        pickup_branch_id=body.pickup_branch_id,
    )
    return _reservation_response(db, reservation)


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
    stmt = _reservation_list_stmt(
        member_id=member_id, book_id=book_id, pickup_branch_id=pickup_branch_id, status=status
    )
    return _page_out(db, stmt, page)


@router.post("/reservations/process-expired", response_model=ExpiredOut)
def process_expired(request: Request, db: SessionDep, staff: StaffOnly) -> ExpiredOut:
    now = now_of(request)
    return ExpiredOut(expired=service.process_expired(db, now, staff.user, settings_of(request).holidays))


@router.get("/reservations/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: PathId, db: SessionDep, principal: CurrentPrincipal) -> ReservationOut:
    reservation = service.get_reservation_or_404(db, reservation_id)
    ensure_own_or_staff(principal, reservation.member_id, _OWN_RESERVATIONS_ONLY)
    return _reservation_response(db, reservation)


@router.get("/members/{member_id}/reservations", response_model=Page[ReservationOut])
def list_member_reservations(
    member_id: PathId,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    book_id: Annotated[int | None, Query()] = None,
    pickup_branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[ReservationStatus | None, Query()] = None,
) -> Page[ReservationOut]:
    member = get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_RESERVATIONS_ONLY)
    stmt = _reservation_list_stmt(
        member_id=member.id, book_id=book_id, pickup_branch_id=pickup_branch_id, status=status
    )
    return _page_out(db, stmt, page)


@router.get("/books/{book_id}/reservations", response_model=Page[ReservationOut])
def list_book_reservations(book_id: PathId, db: SessionDep, _: StaffOnly, page: PageDep) -> Page[ReservationOut]:
    book = catalog.get_book_or_404(db, book_id)
    return _page_out(db, _book_queue_stmt(book.id), page)


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(
    reservation_id: PathId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    now = now_of(request)
    reservation = service.get_reservation_or_404(db, reservation_id)
    ensure_own_or_staff(principal, reservation.member_id, _OWN_RESERVATIONS_ONLY)
    service.cancel_reservation(
        db, now, principal.user, settings_of(request).holidays, reservation, _cancel_reason(principal)
    )
    return _reservation_response(db, reservation)
