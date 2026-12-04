"""Interlibrary loan endpoints (section 26.4)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import (
    PositiveId,
    acting_member_id,
    all_fields,
    apply_filters,
    cancel_reason,
    changed_fields,
    get_or_reference_404,
    now_of,
    require_own,
    search_needle,
    search_page,
    settings_of,
    today_of,
)
from lms.auth.deps import AdminOnly, CurrentPrincipal, Principal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate
from lms.ill import outgoing as outgoing_service
from lms.ill import partners
from lms.ill import requests as request_service
from lms.ill.models import IllOutgoing, IllPartner, IllRequest
from lms.ill.schemas import (
    BranchIn,
    OutgoingCreateIn,
    OutgoingOut,
    OutgoingStatus,
    PartnerCreateIn,
    PartnerOut,
    PartnerPatchIn,
    ProcessOut,
    ReceiveIn,
    RejectIn,
    RenewalAnswerIn,
    RequestCreateIn,
    RequestOut,
    RequestStatus,
    SendIn,
    ShipIn,
    request_out,
)
from lms.members.models import Member
from lms.members.service import get_member_or_404

router = APIRouter(tags=["interlibrary loans"])

PartnerId = PositiveId
RequestId = PositiveId
OutgoingId = PositiveId
MemberId = PositiveId

OWN_REQUESTS_ONLY = "Only your own interlibrary requests can be accessed"


def _request_out(found: IllRequest, now: datetime.datetime) -> RequestOut:
    return request_out(found, now.date())


def _outgoing_out(db: Session, found: IllOutgoing, today: datetime.date) -> OutgoingOut:
    return outgoing_service.to_out(db, found, today)


def _partner_list_stmt(is_active: bool | None) -> sa.Select[tuple[IllPartner]]:
    stmt = sa.select(IllPartner).order_by(IllPartner.code, IllPartner.id)
    return apply_filters(stmt, (IllPartner.is_active, is_active))


def _act(
    request: Request,
    db: Session,
    request_id: int,
    action: Callable[[datetime.datetime, IllRequest], IllRequest],
    *,
    owner: Principal | None = None,
) -> RequestOut:
    """Load an incoming request, let ``action(now, request)`` change it and return the result.

    With ``owner`` the request must belong to that user, unless the user is staff (LIB-AUTH-25).
    """
    now = now_of(request)
    found = request_service.get_request_or_404(db, request_id)
    if owner is not None:
        require_own(owner, found.member_id, OWN_REQUESTS_ONLY)
    return _request_out(action(now, found), now)


def _act_outgoing(
    request: Request,
    db: Session,
    outgoing_id: int,
    action: Callable[[datetime.datetime, IllOutgoing], IllOutgoing],
) -> OutgoingOut:
    """Load an outgoing request, let ``action(now, outgoing)`` change it and return the result."""
    now = now_of(request)
    found = outgoing_service.get_outgoing_or_404(db, outgoing_id)
    return _outgoing_out(db, action(now, found), now.date())


# --- partners ---------------------------------------------------------------------


@router.post("/ill-partners", response_model=PartnerOut, status_code=201)
def create_partner(body: PartnerCreateIn, request: Request, db: SessionDep, admin: AdminOnly) -> PartnerOut:
    return partners.to_out(db, partners.create_partner(db, now_of(request), admin.user, **all_fields(body)))


@router.get("/ill-partners", response_model=Page[PartnerOut])
def list_partners(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    is_active: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
) -> Page[PartnerOut]:
    return search_page(
        db, _partner_list_stmt(is_active), page, search_needle(q), partners.matches, lambda p: partners.to_out(db, p)
    )


@router.get("/ill-partners/{partner_id}", response_model=PartnerOut)
def get_partner(partner_id: PartnerId, db: SessionDep, _: StaffOnly) -> PartnerOut:
    return partners.to_out(db, partners.get_partner_or_404(db, partner_id))


@router.patch("/ill-partners/{partner_id}", response_model=PartnerOut)
def update_partner(
    partner_id: PartnerId, body: PartnerPatchIn, request: Request, db: SessionDep, admin: AdminOnly
) -> PartnerOut:
    now = now_of(request)
    partner = partners.get_partner_or_404(db, partner_id)
    return partners.to_out(db, partners.update_partner(db, now, admin.user, partner, changed_fields(body)))


# --- incoming requests --------------------------------------------------------------


@router.post("/ill-requests", response_model=RequestOut, status_code=201)
def create_request(body: RequestCreateIn, request: Request, db: SessionDep, principal: CurrentPrincipal) -> RequestOut:
    now = now_of(request)
    member_id = acting_member_id(
        principal,
        body.member_id,
        member_sent="member_id must not be sent by a member",
        staff_missing="member_id is required",
    )
    member = get_or_reference_404(db, Member, "member_id", member_id)
    created = request_service.create_request(
        db, now, principal.user, settings_of(request).holidays, member, title=body.title, author=body.author, isbn=body.isbn
    )
    return _request_out(created, now)


@router.get("/ill-requests", response_model=Page[RequestOut])
def list_requests(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    status: Annotated[RequestStatus | None, Query()] = None,
    partner_id: Annotated[int | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
    member_id: Annotated[int | None, Query()] = None,
) -> Page[RequestOut]:
    now = now_of(request)
    stmt = request_service.request_list_stmt(
        now.date(), member_id=member_id, status=status, partner_id=partner_id, overdue=overdue
    )
    return paginate(db, stmt, page, lambda r: _request_out(r, now))


@router.get("/ill-requests/{request_id}", response_model=RequestOut)
def get_request(request_id: RequestId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> RequestOut:
    return _act(request, db, request_id, lambda now, found: found, owner=principal)


@router.get("/members/{member_id}/ill-requests", response_model=Page[RequestOut])
def list_member_requests(
    member_id: MemberId,
    request: Request,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    status: Annotated[RequestStatus | None, Query()] = None,
    partner_id: Annotated[int | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
) -> Page[RequestOut]:
    now = now_of(request)
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_REQUESTS_ONLY)
    stmt = request_service.request_list_stmt(
        now.date(), member_id=member.id, status=status, partner_id=partner_id, overdue=overdue
    )
    return paginate(db, stmt, page, lambda r: _request_out(r, now))


@router.post("/ill-requests/{request_id}/send", response_model=RequestOut)
def send_request(request_id: RequestId, body: SendIn, request: Request, db: SessionDep, staff: StaffOnly) -> RequestOut:
    return _act(
        request, db, request_id, lambda now, found: request_service.send(db, now, staff.user, found, body.partner_id)
    )


@router.post("/ill-requests/{request_id}/reject", response_model=RequestOut)
def reject_request(
    request_id: RequestId, body: RejectIn, request: Request, db: SessionDep, staff: StaffOnly
) -> RequestOut:
    return _act(
        request, db, request_id, lambda now, found: request_service.reject(db, now, staff.user, found, body.reason)
    )


@router.post("/ill-requests/{request_id}/receive", response_model=RequestOut)
def receive_request(
    request_id: RequestId, body: ReceiveIn, request: Request, db: SessionDep, staff: StaffOnly
) -> RequestOut:
    return _act(
        request,
        db,
        request_id,
        lambda now, found: request_service.receive(
            db,
            now,
            staff.user,
            settings_of(request).holidays,
            found,
            partner_due_on=body.partner_due_on,
            replacement_cost=body.replacement_cost,
            pickup_branch_id=body.pickup_branch_id,
        ),
    )


@router.post("/ill-requests/{request_id}/collect", response_model=RequestOut)
def collect_request(request_id: RequestId, request: Request, db: SessionDep, staff: StaffOnly) -> RequestOut:
    return _act(
        request,
        db,
        request_id,
        lambda now, found: request_service.collect(db, now, staff.user, settings_of(request).holidays, found),
    )


@router.post("/ill-requests/{request_id}/return", response_model=RequestOut)
def return_request(
    request_id: RequestId, body: BranchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> RequestOut:
    return _act(
        request,
        db,
        request_id,
        lambda now, found: request_service.return_request(db, now, staff.user, found, body.branch_id),
    )


@router.post("/ill-requests/{request_id}/close", response_model=RequestOut)
def close_request(request_id: RequestId, request: Request, db: SessionDep, staff: StaffOnly) -> RequestOut:
    return _act(request, db, request_id, lambda now, found: request_service.close(db, now, staff.user, found))


@router.post("/ill-requests/{request_id}/report-lost", response_model=RequestOut)
def report_request_lost(request_id: RequestId, request: Request, db: SessionDep, staff: StaffOnly) -> RequestOut:
    return _act(request, db, request_id, lambda now, found: request_service.report_lost(db, now, staff.user, found))


@router.post("/ill-requests/{request_id}/renewal-answer", response_model=RequestOut)
def renewal_answer(
    request_id: RequestId, body: RenewalAnswerIn, request: Request, db: SessionDep, staff: StaffOnly
) -> RequestOut:
    return _act(
        request,
        db,
        request_id,
        lambda now, found: request_service.renewal_answer(
            db,
            now,
            staff.user,
            settings_of(request).holidays,
            found,
            approved=body.approved,
            partner_due_on=body.partner_due_on,
        ),
    )


@router.post("/ill-requests/{request_id}/cancel", response_model=RequestOut)
def cancel_request(
    request_id: RequestId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> RequestOut:
    return _act(
        request,
        db,
        request_id,
        lambda now, found: request_service.cancel(db, now, principal.user, found, reason=cancel_reason(principal)),
        owner=principal,
    )


@router.post("/ill-requests/{request_id}/renewal-request", response_model=RequestOut)
def renewal_request(
    request_id: RequestId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> RequestOut:
    return _act(
        request,
        db,
        request_id,
        lambda now, found: request_service.renewal_request(db, now, principal.user, found),
        owner=principal,
    )


@router.post("/ill/process", response_model=ProcessOut)
def process(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    uncollected, overdue_outgoing = request_service.process(db, now_of(request), staff.user)
    return ProcessOut(uncollected=uncollected, overdue_outgoing=overdue_outgoing)


# --- outgoing requests --------------------------------------------------------------


@router.post("/ill-outgoing", response_model=OutgoingOut, status_code=201)
def create_outgoing(body: OutgoingCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> OutgoingOut:
    now = now_of(request)
    created = outgoing_service.create_outgoing(db, now, staff.user, partner_id=body.partner_id, book_id=body.book_id)
    return _outgoing_out(db, created, now.date())


@router.get("/ill-outgoing", response_model=Page[OutgoingOut])
def list_outgoing(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    status: Annotated[OutgoingStatus | None, Query()] = None,
    partner_id: Annotated[int | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
) -> Page[OutgoingOut]:
    today = today_of(request)
    stmt = outgoing_service.outgoing_list_stmt(today, status=status, partner_id=partner_id, overdue=overdue)
    return paginate(db, stmt, page, lambda o: _outgoing_out(db, o, today))


@router.get("/ill-outgoing/{outgoing_id}", response_model=OutgoingOut)
def get_outgoing(outgoing_id: OutgoingId, request: Request, db: SessionDep, _: StaffOnly) -> OutgoingOut:
    return _outgoing_out(db, outgoing_service.get_outgoing_or_404(db, outgoing_id), today_of(request))


@router.post("/ill-outgoing/{outgoing_id}/ship", response_model=OutgoingOut)
def ship_outgoing(
    outgoing_id: OutgoingId, body: ShipIn, request: Request, db: SessionDep, staff: StaffOnly
) -> OutgoingOut:
    return _act_outgoing(
        request, db, outgoing_id, lambda now, found: outgoing_service.ship(db, now, staff.user, found, body.copy_id)
    )


@router.post("/ill-outgoing/{outgoing_id}/decline", response_model=OutgoingOut)
def decline_outgoing(outgoing_id: OutgoingId, request: Request, db: SessionDep, staff: StaffOnly) -> OutgoingOut:
    return _act_outgoing(
        request, db, outgoing_id, lambda now, found: outgoing_service.decline(db, now, staff.user, found)
    )


@router.post("/ill-outgoing/{outgoing_id}/returned", response_model=OutgoingOut)
def outgoing_returned(
    outgoing_id: OutgoingId, body: BranchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> OutgoingOut:
    return _act_outgoing(
        request,
        db,
        outgoing_id,
        lambda now, found: outgoing_service.returned(
            db, now, staff.user, settings_of(request).holidays, found, body.branch_id
        ),
    )


@router.post("/ill-outgoing/{outgoing_id}/report-lost", response_model=OutgoingOut)
def outgoing_report_lost(
    outgoing_id: OutgoingId, request: Request, db: SessionDep, staff: StaffOnly
) -> OutgoingOut:
    return _act_outgoing(
        request, db, outgoing_id, lambda now, found: outgoing_service.report_lost(db, now, staff.user, found)
    )
