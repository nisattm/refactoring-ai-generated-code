"""Purchase suggestion endpoints (section 33.3)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy.orm import Session

from lms.api.common import (
    UNSET_ROUTE,
    MemberOnly,
    PositiveId,
    is_member,
    no_content,
    not_found,
    now_of,
    own_member,
    paginate_mapped,
    paginate_rows,
    reject_nulls,
    require_own,
    settings_of,
)
from lms.auth.deps import AnyUser, CurrentPrincipal, Principal, StaffOnly
from lms.catalog.models import Book
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.pagination import Page, PageDep, paginate
from lms.members.models import Member
from lms.members.service import get_member_or_404
from lms.purchasing.schemas import OrderOut
from lms.purchasing.service import order_response
from lms.suggestions import ordering, review, service
from lms.suggestions.models import Suggestion
from lms.suggestions.schemas import (
    ApprovalPatchIn,
    ApproveIn,
    MemberSuggestionsOut,
    MergeIn,
    OrderIn,
    ProcessOut,
    RejectIn,
    SuggestIn,
    SuggestionOut,
    SuggestionStatus,
    SuggestPatchIn,
    SupporterOut,
    SupportIn,
)

router = APIRouter(tags=["suggestions"])

SuggestionId = PositiveId
MemberId = PositiveId

#: The fields of a suggestion that must not be set to null.
SUGGESTION_REQUIRED_FIELDS = ("title", "author_text", "reason", "branch_id")

OWN_SUGGESTIONS_CHANGE = "Only your own suggestions can be changed"
OWN_SUGGESTIONS_ACCESS = "Only your own suggestions can be accessed"


def _viewer(principal: Principal, *, hide_member_id: bool = False) -> service.Viewer:
    if is_member(principal):
        return service.Viewer(member_id=principal.user.member_id, hide_member_id=hide_member_id)
    return service.STAFF


def _check_member_field(principal: Principal, sent_id: int | None) -> None:
    """Members suggest for themselves, librarians and admins name the member (422 otherwise)."""
    if is_member(principal):
        if sent_id is not None:
            raise ValidationFailed.single("member_id", "members suggest for themselves and must not send member_id")
    elif sent_id is None:
        raise ValidationFailed.single("member_id", "member_id is required for librarians and admins")


def _resolve_member(db: Session, principal: Principal, sent_id: int | None) -> Member:
    """The member a suggestion is made for: the user themselves, or the member a staff user named."""
    if is_member(principal):
        return own_member(db, principal)
    assert sent_id is not None  # checked by _check_member_field
    return service.get_member_or_reference_404(db, sent_id)


def _existing_book(db: Session, book_id: int) -> Book:
    """The book named in a request body; an unknown book is a validation problem (422)."""
    book = db.get(Book, book_id)
    if book is None:
        raise ValidationFailed.single("book_id", f"book {book_id} does not exist")
    return book


def _require_own(principal: Principal, suggestion: Suggestion) -> None:
    """LIB-AUTH-25."""
    require_own(principal, suggestion.member_id, OWN_SUGGESTIONS_CHANGE)


# --- suggesting and reading -----------------------------------------------------------------------


@router.post("/suggestions", response_model=SuggestionOut, status_code=201, **UNSET_ROUTE)
def suggest(body: SuggestIn, request: Request, db: SessionDep, principal: CurrentPrincipal) -> SuggestionOut:
    now = now_of(request)
    _check_member_field(principal, body.member_id)
    service.check_year(body.publication_year, now.date())
    branch = service.require_known_branch(db, body.branch_id)
    member = _resolve_member(db, principal, body.member_id)
    suggestion = service.suggest(
        db,
        now,
        principal.user,
        member,
        branch,
        title=body.title,
        author_text=body.author_text,
        isbn=body.isbn,
        publication_year=body.publication_year,
        reason=body.reason,
    )
    return service.to_out(db, suggestion, _viewer(principal))


@router.get("/suggestions", response_model=Page[SuggestionOut], **UNSET_ROUTE)
def list_suggestions(
    db: SessionDep,
    principal: AnyUser,
    page: PageDep,
    status: Annotated[SuggestionStatus | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    member_id: Annotated[int | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    isbn: Annotated[str | None, Query()] = None,
) -> Page[SuggestionOut]:
    viewer = _viewer(principal, hide_member_id=True)
    stmt = service.list_stmt(viewer, status=status, branch_id=branch_id, member_id=member_id, q=q, isbn=isbn)
    result = paginate(db, stmt, page)
    return paginate_mapped(result, lambda items: service.to_outs(db, items, viewer), page_type=Page[SuggestionOut])


@router.get("/suggestions/{suggestion_id}", response_model=SuggestionOut, **UNSET_ROUTE)
def get_suggestion(suggestion_id: SuggestionId, db: SessionDep, principal: AnyUser) -> SuggestionOut:
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    if is_member(principal) and not suggestion.is_open and suggestion.member_id != principal.user.member_id:
        raise not_found("suggestion", suggestion_id)  # LIB-SUG-12
    return service.to_out(db, suggestion, _viewer(principal))


@router.patch("/suggestions/{suggestion_id}", response_model=SuggestionOut, **UNSET_ROUTE)
def update_suggestion(
    suggestion_id: SuggestionId, body: SuggestPatchIn, request: Request, db: SessionDep, principal: MemberOnly
) -> SuggestionOut:
    now = now_of(request)
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    reject_nulls(fields, SUGGESTION_REQUIRED_FIELDS)
    service.check_year(fields.get("publication_year"), now.date())
    if "branch_id" in fields:
        service.require_known_branch(db, fields["branch_id"])
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    _require_own(principal, suggestion)
    updated = service.update(db, now, principal.user, suggestion, fields)
    return service.to_out(db, updated, _viewer(principal))


@router.post("/suggestions/{suggestion_id}/withdraw", response_model=SuggestionOut, **UNSET_ROUTE)
def withdraw_suggestion(
    suggestion_id: SuggestionId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> SuggestionOut:
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    _require_own(principal, suggestion)
    withdrawn = service.withdraw(db, now_of(request), principal.user, suggestion, by_member=is_member(principal))
    return service.to_out(db, withdrawn, _viewer(principal))


# --- support -------------------------------------------------------------------------------------


@router.post("/suggestions/{suggestion_id}/support", response_model=SuggestionOut, status_code=201, **UNSET_ROUTE)
def support_suggestion(
    suggestion_id: SuggestionId,
    request: Request,
    db: SessionDep,
    principal: MemberOnly,
    body: SupportIn | None = None,
) -> SuggestionOut:
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    member = own_member(db, principal)
    reserve = body.reserve_on_arrival if body is not None else True
    service.support(db, now_of(request), principal.user, member, suggestion, reserve)
    return service.to_out(db, suggestion, _viewer(principal))


@router.delete("/suggestions/{suggestion_id}/support", status_code=204)
def stop_supporting(suggestion_id: SuggestionId, request: Request, db: SessionDep, principal: MemberOnly) -> Response:
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    service.remove_support(db, now_of(request), principal.user, own_member(db, principal), suggestion)
    return no_content()


@router.get("/suggestions/{suggestion_id}/supporters", response_model=Page[SupporterOut])
def list_supporters(suggestion_id: SuggestionId, db: SessionDep, _: StaffOnly, page: PageDep) -> Page[SupporterOut]:
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    stmt = service.supporters_stmt(suggestion.id)
    return paginate_rows(db, stmt, page, service.supporter_out, page_type=Page[SupporterOut])


@router.get("/members/{member_id}/suggestions", response_model=MemberSuggestionsOut, **UNSET_ROUTE)
def member_suggestions(member_id: MemberId, db: SessionDep, principal: CurrentPrincipal) -> MemberSuggestionsOut:
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_SUGGESTIONS_ACCESS)
    own, supported = service.member_suggestions(db, member.id, _viewer(principal))
    return MemberSuggestionsOut(own=own, supported=supported)


# --- review --------------------------------------------------------------------------------------


@router.post("/suggestions/{suggestion_id}/approve", response_model=SuggestionOut, **UNSET_ROUTE)
def approve_suggestion(
    suggestion_id: SuggestionId, body: ApproveIn, request: Request, db: SessionDep, staff: StaffOnly
) -> SuggestionOut:
    review.check_approval_rights(staff.user, body.quantity, body.estimated_price)  # LIB-SUG-20
    book = _existing_book(db, body.book_id)
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    approved = review.approve(
        db,
        now_of(request),
        staff.user,
        suggestion,
        book=book,
        quantity=body.quantity,
        estimated_price=body.estimated_price,
        review_note=body.review_note,
    )
    return service.to_out(db, approved, service.STAFF)


@router.patch("/suggestions/{suggestion_id}/approval", response_model=SuggestionOut, **UNSET_ROUTE)
def change_approval(
    suggestion_id: SuggestionId, body: ApprovalPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> SuggestionOut:
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    reject_nulls(fields)
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    changed = review.change_approval(db, now_of(request), staff.user, suggestion, fields)
    return service.to_out(db, changed, service.STAFF)


@router.post("/suggestions/{suggestion_id}/reject", response_model=SuggestionOut, **UNSET_ROUTE)
def reject_suggestion(
    suggestion_id: SuggestionId, body: RejectIn, request: Request, db: SessionDep, staff: StaffOnly
) -> SuggestionOut:
    suggestion = service.get_suggestion_or_404(db, suggestion_id)
    rejected = review.reject(
        db,
        now_of(request),
        staff.user,
        settings_of(request).holidays,
        suggestion,
        reject_reason=body.reject_reason,
        review_note=body.review_note,
        book_id=body.book_id,
    )
    return service.to_out(db, rejected, service.STAFF)


@router.post("/suggestions/{suggestion_id}/merge", response_model=SuggestionOut, **UNSET_ROUTE)
def merge_suggestion(
    suggestion_id: SuggestionId, body: MergeIn, request: Request, db: SessionDep, staff: StaffOnly
) -> SuggestionOut:
    if body.into_suggestion_id == suggestion_id:
        raise ValidationFailed.single("into_suggestion_id", "a suggestion cannot be merged into itself")
    source = service.get_suggestion_or_404(db, suggestion_id)
    target = review.merge(db, now_of(request), staff.user, source, body.into_suggestion_id)
    return service.to_out(db, target, service.STAFF)


# --- ordering and expiry -----------------------------------------------------------------------


@router.post("/suggestions/order", response_model=OrderOut, status_code=201)
def order_suggestions(body: OrderIn, request: Request, db: SessionDep, staff: StaffOnly) -> OrderOut:
    purchase_order = ordering.order(
        db,
        now_of(request),
        staff.user,
        supplier_id=body.supplier_id,
        branch_id=body.branch_id,
        suggestion_ids=body.suggestion_ids,
    )
    return order_response(db, purchase_order)


@router.post("/suggestions/process", response_model=ProcessOut)
def process_suggestions(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    return ordering.process(db, now_of(request), staff.user)
