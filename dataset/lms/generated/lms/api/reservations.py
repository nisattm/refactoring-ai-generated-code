"""Reservation endpoints (section 10.2)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import (
    PositiveId,
    acting_member_id,
    apply_filters,
    cancel_reason,
    not_found,
    now_of,
    require_own,
    settings_of,
)
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.catalog.models import Book
from lms.core.db import SessionDep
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

ReservationId = PositiveId
MemberId = PositiveId
BookId = PositiveId

OWN_RESERVATIONS_ONLY = "Only your own reservations can be accessed"


def _page_out(db: Session, stmt: sa.Select[tuple[Reservation]], page: PageParams) -> Page[ReservationOut]:
    return paginate(db, stmt, page, lambda r: reservation_out(r, service.queue_position(db, r)))


def _reservation_filters(
    stmt: sa.Select[tuple[Reservation]],
    *,
    member_id: int | None = None,
    book_id: int | None = None,
    pickup_branch_id: int | None = None,
    status: str | None = None,
) -> sa.Select[tuple[Reservation]]:
    return apply_filters(
        stmt,
        (Reservation.member_id, member_id),
        (Reservation.book_id, book_id),
        (Reservation.pickup_branch_id, pickup_branch_id),
        (Reservation.status, status),
    )


def _active_book_reservations_stmt(book_id: int) -> sa.Select[tuple[Reservation]]:
    """The active reservations of a book in queue order."""
    return (
        sa.select(Reservation)
        .where(Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES))
        .order_by(Reservation.created_at, Reservation.id)
    )


@router.post("/reservations", response_model=ReservationOut, status_code=201)
def create_reservation(
    body: ReservationCreateIn, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    member_id = acting_member_id(
        principal,
        body.member_id,
        member_sent="a member reserves for themselves and must not send member_id",
        staff_missing="member_id is required",
        no_record="The user has no member record",
    )
    settings = settings_of(request)
    now = now_of(request)
    reservation = service.create_reservation(
        db,
        now,
        principal.user,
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
    stmt = _reservation_filters(
        sa.select(Reservation).order_by(Reservation.id),
        member_id=member_id,
        book_id=book_id,
        pickup_branch_id=pickup_branch_id,
        status=status,
    )
    return _page_out(db, stmt, page)


@router.post("/reservations/process-expired", response_model=ExpiredOut)
def process_expired(request: Request, db: SessionDep, staff: StaffOnly) -> ExpiredOut:
    return ExpiredOut(expired=service.process_expired(db, now_of(request), staff.user, settings_of(request).holidays))


@router.get("/reservations/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: ReservationId, db: SessionDep, principal: CurrentPrincipal) -> ReservationOut:
    reservation = service.get_reservation_or_404(db, reservation_id)
    require_own(principal, reservation.member_id, OWN_RESERVATIONS_ONLY)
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
    require_own(principal, member.id, OWN_RESERVATIONS_ONLY)
    stmt = _reservation_filters(
        sa.select(Reservation).where(Reservation.member_id == member.id).order_by(Reservation.id),
        book_id=book_id,
        pickup_branch_id=pickup_branch_id,
        status=status,
    )
    return _page_out(db, stmt, page)


@router.get("/books/{book_id}/reservations", response_model=Page[ReservationOut])
def list_book_reservations(book_id: BookId, db: SessionDep, _: StaffOnly, page: PageDep) -> Page[ReservationOut]:
    if db.get(Book, book_id) is None:
        raise not_found("book", book_id)
    return _page_out(db, _active_book_reservations_stmt(book_id), page)


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(
    reservation_id: ReservationId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> ReservationOut:
    now = now_of(request)
    reservation = service.get_reservation_or_404(db, reservation_id)
    require_own(principal, reservation.member_id, OWN_RESERVATIONS_ONLY)
    service.cancel_reservation(
        db, now, principal.user, settings_of(request).holidays, reservation, cancel_reason(principal)
    )
    return reservation_out(reservation, service.queue_position(db, reservation))
