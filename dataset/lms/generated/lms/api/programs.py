"""Reading program endpoints (section 34.3)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from lms.api.common import (
    UNSET_ROUTE,
    MemberOnly,
    PositiveId,
    acting_member_id,
    get_or_reference_404,
    is_member,
    no_content,
    not_found,
    now_of,
    own_member,
    paginate_mapped,
    require_own,
    settings_of,
)
from lms.auth.deps import AnyUser, Principal, StaffOnly
from lms.catalog.models import Book
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.pagination import Page, PageDep, paginate, paginate_sequence
from lms.members.models import Member
from lms.members.service import get_member_or_404
from lms.programs import entries, participation, process, programs
from lms.programs.models import Participation, Program
from lms.programs.schemas import (
    BookOut,
    BooksIn,
    BooksOut,
    CertificateOut,
    CopyIn,
    EntryIn,
    EntryOut,
    EntrySource,
    JoinIn,
    LeaderboardOut,
    LeaveIn,
    MemberProgramOut,
    ParticipantOut,
    ParticipationOut,
    ParticipationStatus,
    ProcessOut,
    ProgramCreateIn,
    ProgramOut,
    ProgramPatchIn,
    ProgramStatus,
    VisibilityIn,
    entry_out,
)

router = APIRouter(tags=["programs"])

ProgramId = PositiveId
ParticipationId = PositiveId
EntryId = PositiveId
MemberId = PositiveId

#: LIB-AUTH-25: a member may only read their own participations.
OWN_DATA_ONLY = "Only your own data can be read"

#: Only these program statuses are visible to members (LIB-RDP-07).
MEMBER_VISIBLE_STATUSES = ("published", "closed")


def _visible_program(db: SessionDep, program_id: int, principal: Principal) -> Program:
    """LIB-RDP-07: members do not see ``draft`` and ``cancelled`` programs."""
    program = programs.get_program_or_404(db, program_id)
    if is_member(principal) and program.status not in MEMBER_VISIBLE_STATUSES:
        raise not_found("program", program_id)
    return program


def _participation_for(db: SessionDep, participation_id: int, principal: Principal) -> Participation:
    found = entries.get_participation_or_404(db, participation_id)
    require_own(principal, found.member_id, OWN_DATA_ONLY)
    return found


def _program_out(db: SessionDep, program: Program, principal: Principal) -> ProgramOut:
    result = programs.to_out(db, program)
    if is_member(principal):
        mine = participation.find(db, program.id, principal.user.member_id) if principal.user.member_id else None
        result.my_participation = participation.out(db, mine) if mine is not None else None
    return result


def _target_member(db: SessionDep, principal: Principal, member_id: int | None) -> Member:
    """LIB-RDP-10: members act for themselves, staff name the member."""
    acting_id = acting_member_id(
        principal, member_id, member_sent="members act for themselves and must not send member_id"
    )
    if is_member(principal):
        return own_member(db, principal)
    return get_or_reference_404(db, Member, "member_id", acting_id)


def _set_public(found: Participation, public: bool) -> None:
    """Show or hide a participation on the leaderboard (LIB-RDP-12)."""
    found.public = public


class _MemberProgramConverter:
    """Converts the participations of one member; the service shares a lookup cache between the rows."""

    def __init__(self, db: SessionDep) -> None:
        self._db = db
        self._cache: dict[int, dict[int, int]] = {}

    def __call__(self, found: Participation) -> MemberProgramOut:
        return participation.member_program_out(self._db, found, self._cache)


def _existing_book(db: SessionDep, book_id: int) -> Book:
    """The book named in a request body; unknown books are a validation problem (422)."""
    book = db.get(Book, book_id)
    if book is None:
        raise ValidationFailed.single("book_id", f"book {book_id} does not exist")
    return book


# --- programs -----------------------------------------------------------------------------------


@router.post("/programs", response_model=ProgramOut, status_code=201, **UNSET_ROUTE)
def create_program(body: ProgramCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> ProgramOut:
    program = programs.create_program(db, now_of(request), staff.user, body.model_dump())
    return programs.to_out(db, program)


@router.get("/programs", response_model=Page[ProgramOut], **UNSET_ROUTE)
def list_programs(
    request: Request,
    db: SessionDep,
    principal: AnyUser,
    page: PageDep,
    status: Annotated[ProgramStatus | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    running: Annotated[bool | None, Query()] = None,
) -> Page[ProgramOut]:
    stmt = programs.list_stmt(
        status=status,
        branch_id=branch_id,
        running=running,
        today=now_of(request).date(),
        member_view=is_member(principal),
    )
    return paginate(db, stmt, page, lambda program: _program_out(db, program, principal))


@router.get("/programs/{program_id}", response_model=ProgramOut, **UNSET_ROUTE)
def get_program(program_id: ProgramId, db: SessionDep, principal: AnyUser) -> ProgramOut:
    return _program_out(db, _visible_program(db, program_id, principal), principal)


@router.patch("/programs/{program_id}", response_model=ProgramOut, **UNSET_ROUTE)
def update_program(
    program_id: ProgramId, body: ProgramPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> ProgramOut:
    program = programs.get_program_or_404(db, program_id)
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    programs.update_program(db, now_of(request), staff.user, program, fields)
    return programs.to_out(db, program)


@router.post("/programs/process", response_model=ProcessOut)
def process_programs(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    return process.process(db, now_of(request), staff.user)


@router.post("/programs/{program_id}/publish", response_model=ProgramOut, **UNSET_ROUTE)
def publish_program(program_id: ProgramId, request: Request, db: SessionDep, staff: StaffOnly) -> ProgramOut:
    program = programs.get_program_or_404(db, program_id)
    programs.publish(db, now_of(request), staff.user, program)
    return programs.to_out(db, program)


@router.post("/programs/{program_id}/cancel", response_model=ProgramOut, **UNSET_ROUTE)
def cancel_program(program_id: ProgramId, request: Request, db: SessionDep, staff: StaffOnly) -> ProgramOut:
    program = programs.get_program_or_404(db, program_id)
    programs.cancel(db, now_of(request), staff.user, program)
    return programs.to_out(db, program)


@router.post("/programs/{program_id}/copy", response_model=ProgramOut, status_code=201, **UNSET_ROUTE)
def copy_program(
    program_id: ProgramId, body: CopyIn, request: Request, db: SessionDep, staff: StaffOnly
) -> ProgramOut:
    source = programs.get_program_or_404(db, program_id)
    copy = programs.copy_program(db, now_of(request), staff.user, source, body.starts_on)
    return programs.to_out(db, copy)


# --- featured books -----------------------------------------------------------------------------


def _books_out(rows: list[tuple[int, str]]) -> BooksOut:
    return BooksOut(items=[BookOut(book_id=book_id, title=title) for book_id, title in rows])


@router.put("/programs/{program_id}/books", response_model=BooksOut)
def set_books(program_id: ProgramId, body: BooksIn, request: Request, db: SessionDep, staff: StaffOnly) -> BooksOut:
    program = programs.get_program_or_404(db, program_id)
    return _books_out(programs.set_books(db, now_of(request), staff.user, program, body.book_ids))


@router.get("/programs/{program_id}/books", response_model=BooksOut)
def get_books(program_id: ProgramId, db: SessionDep, principal: AnyUser) -> BooksOut:
    program = _visible_program(db, program_id, principal)
    return _books_out(programs.featured_books(db, program.id))


# --- joining and leaving ------------------------------------------------------------------------


@router.post("/programs/{program_id}/join", response_model=ParticipationOut, status_code=201)
def join_program(
    program_id: ProgramId, request: Request, db: SessionDep, principal: AnyUser, body: JoinIn | None = None
) -> ParticipationOut:
    body = body or JoinIn()
    program = programs.get_program_or_404(db, program_id)
    member = _target_member(db, principal, body.member_id)
    holidays = settings_of(request).holidays
    joined = participation.join(db, now_of(request), holidays, principal.user, program, member, body.public)
    return participation.out(db, joined)


@router.post("/programs/{program_id}/leave", response_model=ParticipationOut)
def leave_program(
    program_id: ProgramId, request: Request, db: SessionDep, principal: AnyUser, body: LeaveIn | None = None
) -> ParticipationOut:
    body = body or LeaveIn()
    program = programs.get_program_or_404(db, program_id)
    member = _target_member(db, principal, body.member_id)
    left = participation.leave(db, now_of(request), principal.user, program, member)
    return participation.out(db, left)


@router.patch("/participations/{participation_id}", response_model=ParticipationOut)
def set_visibility(
    participation_id: ParticipationId, body: VisibilityIn, db: SessionDep, principal: MemberOnly
) -> ParticipationOut:
    found = _participation_for(db, participation_id, principal)
    _set_public(found, body.public)
    return participation.out(db, found)


# --- participants and leaderboard ---------------------------------------------------------------


@router.get("/programs/{program_id}/participants", response_model=Page[ParticipantOut])
def list_participants(
    program_id: ProgramId,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    status: Annotated[ParticipationStatus | None, Query()] = None,
) -> Page[ParticipantOut]:
    program = programs.get_program_or_404(db, program_id)
    return paginate_sequence(participation.participants(db, program.id, status), page)


@router.get(
    "/programs/{program_id}/leaderboard", response_model=Page[LeaderboardOut], response_model_exclude_none=True
)
def get_leaderboard(program_id: ProgramId, db: SessionDep, principal: AnyUser, page: PageDep) -> Page[LeaderboardOut]:
    program = _visible_program(db, program_id, principal)
    rows = participation.leaderboard(db, program.id, staff=not is_member(principal))
    return paginate_sequence(rows, page)


# --- entries ------------------------------------------------------------------------------------


@router.get("/participations/{participation_id}/entries", response_model=Page[EntryOut])
def list_entries(
    participation_id: ParticipationId,
    db: SessionDep,
    principal: AnyUser,
    page: PageDep,
    source: Annotated[EntrySource | None, Query()] = None,
) -> Page[EntryOut]:
    found = _participation_for(db, participation_id, principal)
    result = paginate(db, entries.entries_stmt(found.id, source), page)

    def convert(items: list) -> list[EntryOut]:
        titles = entries.book_titles(db, items)
        return [entry_out(e, titles.get(e.book_id) if e.book_id is not None else None) for e in items]

    return paginate_mapped(result, convert, page_type=Page[EntryOut])


@router.post("/participations/{participation_id}/entries", response_model=EntryOut, status_code=201)
def add_entry(
    participation_id: ParticipationId, body: EntryIn, request: Request, db: SessionDep, staff: StaffOnly
) -> EntryOut:
    found = entries.get_participation_or_404(db, participation_id)
    book = _existing_book(db, body.book_id)
    program = programs.get_program_or_404(db, found.program_id)
    entry = entries.add_manual(db, now_of(request), staff.user, found, program, book, body.note)
    return entry_out(entry, book.title)


@router.delete("/program-entries/{entry_id}", status_code=204)
def remove_entry(entry_id: EntryId, request: Request, db: SessionDep, staff: StaffOnly) -> Response:
    entry = entries.get_entry_or_404(db, entry_id)
    entries.remove_manual(db, now_of(request), staff.user, entry)
    return no_content()


@router.get("/participations/{participation_id}/certificate", response_model=CertificateOut)
def get_certificate(participation_id: ParticipationId, db: SessionDep, principal: AnyUser) -> CertificateOut:
    found = _participation_for(db, participation_id, principal)
    return participation.certificate(db, found)


@router.get("/members/{member_id}/programs", response_model=Page[MemberProgramOut])
def member_programs(member_id: MemberId, db: SessionDep, principal: AnyUser, page: PageDep) -> Page[MemberProgramOut]:
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_DATA_ONLY)
    return paginate(db, participation.member_programs_stmt(member.id), page, _MemberProgramConverter(db))
