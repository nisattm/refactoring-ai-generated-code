"""Donors, merging, history and the donor wall (LIB-DON-01 to LIB-DON-07, LIB-DON-34, LIB-DON-40)."""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.core.errors import Conflict, ValidationFailed
from lms.core.money import ZERO, format_amount
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.donations import usage
from lms.donations.common import copy_fields, fmt_date, not_found
from lms.donations.models import Donation, Donor, Receiving
from lms.donations.rules import (
    KIND_PERSON,
    LEVEL_NONE,
    LEVEL_RANK,
    OPEN_STATUSES,
    date_range,
    level_of,
)
from lms.donations.schemas import DonorOut, DonorYearOut, HistoryOut, WallDonorOut, WallOut
from lms.members.models import Member

_DONOR_COMPUTED_FIELDS = ("created_at", "level", "value_this_year")


@dataclass(frozen=True)
class NewDonor:
    """The data of a donor that is created."""

    kind: str
    name: str
    email: str | None = None
    phone: str | None = None
    member_id: int | None = None
    anonymous: bool = False


def get_donor_or_404(db: Session, donor_id: int) -> Donor:
    donor = db.get(Donor, donor_id)
    if donor is None:
        raise not_found("donor", donor_id)
    return donor


def donor_out(donor: Donor, year_value: Decimal) -> DonorOut:
    return DonorOut(
        **copy_fields(DonorOut, donor, *_DONOR_COMPUTED_FIELDS),
        created_at=format_datetime(donor.created_at),
        level=level_of(year_value),
        value_this_year=format_amount(year_value),
    )


def to_out(db: Session, now: datetime.datetime, donor: Donor) -> DonorOut:
    return donor_out(donor, usage.donor_year_value(db, donor.id, now.year))


def _email_taken(db: Session, email: str, own_id: int | None = None) -> bool:
    """Whether another donor (not ``own_id``) has this e-mail address."""
    stmt = sa.select(Donor.id).where(Donor.email_key == normalize(email))
    if own_id is not None:
        stmt = stmt.where(Donor.id != own_id)
    return db.scalar(stmt) is not None


def _check_email_free(db: Session, email: str | None, *, own_id: int | None = None) -> None:
    if email is not None and _email_taken(db, email, own_id):
        raise Conflict("A donor with this e-mail address already exists", details={"field": "email"})


def _snapshot(donor: Donor) -> dict[str, Any]:
    return {
        "name": donor.name,
        "email": donor.email,
        "phone": donor.phone,
        "anonymous": donor.anonymous,
        "is_active": donor.is_active,
    }


def new_donor(db: Session, now: datetime.datetime, data: NewDonor) -> Donor:
    donor = Donor(
        kind=data.kind,
        phone=data.phone,
        member_id=data.member_id,
        anonymous=data.anonymous,
        is_active=True,
        created_at=now,
    )
    donor.set_name(data.name)
    donor.set_email(data.email)
    db.add(donor)
    db.flush()
    return donor


def _donor_created_event(db: Session, now: datetime.datetime, actor: User, donor: Donor) -> None:
    record(
        db,
        at=now,
        event="donor_created",
        actor_user_id=actor.id,
        entity_type="donor",
        entity_id=donor.id,
        details={"kind": donor.kind, "name": donor.name, "member_id": donor.member_id, "anonymous": donor.anonymous},
    )


def create_donor(db: Session, now: datetime.datetime, actor: User, data: NewDonor | Mapping[str, Any]) -> Donor:
    """LIB-DON-01, LIB-DON-02. ``data`` is a ``NewDonor`` or a mapping with its fields."""
    spec = data if isinstance(data, NewDonor) else NewDonor(**data)
    if spec.member_id is not None:
        if spec.kind != KIND_PERSON:
            raise ValidationFailed.single("kind", "a donor with a member_id must be of kind person")
        if db.get(Member, spec.member_id) is None:
            raise ValidationFailed.single("member_id", f"member {spec.member_id} does not exist")
    _check_email_free(db, spec.email)
    if spec.member_id is not None and usage.donor_of_member(db, spec.member_id) is not None:
        raise Conflict("The member already has a donor", details={"field": "member_id"})
    donor = new_donor(db, now, spec)
    _donor_created_event(db, now, actor, donor)
    return donor


def member_donor(db: Session, now: datetime.datetime, actor: User, member: Member) -> Donor:
    """LIB-DON-02: the member's own donor, created when missing."""
    donor = usage.donor_of_member(db, member.id)
    if donor is not None:
        return donor
    email = None if _email_taken(db, member.email) else member.email
    donor = new_donor(db, now, NewDonor(kind=KIND_PERSON, name=member.full_name, email=email, member_id=member.id))
    _donor_created_event(db, now, actor, donor)
    return donor


def _require_can_update(db: Session, donor: Donor, fields: dict[str, Any]) -> None:
    if donor.merged_into_id is not None:
        raise Conflict("The donor was merged", code="DONOR_MERGED", details={"id": donor.id})
    if "email" in fields:
        _check_email_free(db, fields["email"], own_id=donor.id)
    if fields.get("is_active") is False and donor.is_active:
        open_ids = usage.open_donation_ids(db, donor.id)
        if open_ids:
            raise Conflict(
                "The donor has open donations",
                code="DONOR_HAS_OPEN_DONATIONS",
                details={"donation_ids": open_ids},
            )


def _apply_fields(donor: Donor, fields: dict[str, Any]) -> None:
    for name, value in fields.items():
        if name == "name":
            donor.set_name(value)
        elif name == "email":
            donor.set_email(value)
        else:
            setattr(donor, name, value)


def update_donor(db: Session, now: datetime.datetime, actor: User, donor: Donor, fields: dict[str, Any]) -> Donor:
    """LIB-DON-04, LIB-DON-05."""
    _require_can_update(db, donor, fields)
    diff = changes(_snapshot(donor), fields)
    _apply_fields(donor, fields)
    if diff:
        record(
            db,
            at=now,
            event="donor_updated",
            actor_user_id=actor.id,
            entity_type="donor",
            entity_id=donor.id,
            details=diff,
        )
    return donor


def _merge_conflict(donor: Donor, message: str) -> Conflict:
    return Conflict(message, code="DONOR_MERGE_CONFLICT", details={"id": donor.id})


def _require_mergeable(donor: Donor, target: Donor) -> None:
    if donor.merged_into_id is not None or target.merged_into_id is not None:
        raise Conflict("A donor was already merged", code="DONOR_MERGED", details={"id": donor.id})
    if donor.member_id is not None and target.member_id is not None:
        raise _merge_conflict(donor, "Both donors belong to a member")
    if donor.member_id is not None and target.kind != KIND_PERSON:
        raise _merge_conflict(donor, "A donor of a member cannot be merged into an organization")


def _move_donations(db: Session, donor: Donor, target: Donor) -> list[int]:
    """Give the donations of ``donor`` to ``target``; returns their ids."""
    moved = [d.id for d in db.scalars(sa.select(Donation).where(Donation.donor_id == donor.id).order_by(Donation.id))]
    db.execute(sa.update(Donation).where(Donation.donor_id == donor.id).values(donor_id=target.id))
    return moved


def _move_identity(db: Session, donor: Donor, target: Donor) -> None:
    """Move the member and the e-mail address of ``donor`` to ``target``, unless ``target`` has its own."""
    moved_member = donor.member_id if target.member_id is None else None
    moved_email = (donor.email, donor.email_key) if target.email is None and donor.email is not None else None
    if moved_member is not None:
        donor.member_id = None
    if moved_email is not None:
        donor.email = None
        donor.email_key = None
    # The member id and the e-mail key are unique columns: ``donor`` must give them up in a flush of its own
    # before ``target`` takes them, or the database would see two rows with the same value.
    db.flush()
    if moved_member is not None:
        target.member_id = moved_member
    if moved_email is not None:
        target.email, target.email_key = moved_email
    db.flush()


def merge(db: Session, now: datetime.datetime, actor: User, donor: Donor, target: Donor) -> Donor:
    """LIB-DON-06."""
    _require_mergeable(donor, target)
    moved = _move_donations(db, donor, target)
    donor.is_active = False
    donor.merged_into_id = target.id
    _move_identity(db, donor, target)
    record(
        db,
        at=now,
        event="donors_merged",
        actor_user_id=actor.id,
        entity_type="donor",
        entity_id=donor.id,
        details={"into_donor_id": target.id, "donation_ids": moved},
    )
    return target


def _donor_list_stmt(q: str | None, kind: str | None, is_active: bool | None) -> sa.Select[tuple[Donor]]:
    stmt = sa.select(Donor).order_by(Donor.name_key, Donor.id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(
            sa.or_(
                Donor.name_key.contains(needle, autoescape=True), Donor.email_key.contains(needle, autoescape=True)
            )
        )
    if kind is not None:
        stmt = stmt.where(Donor.kind == kind)
    if is_active is not None:
        stmt = stmt.where(Donor.is_active.is_(is_active))
    return stmt


def list_donors(
    db: Session,
    now: datetime.datetime,
    *,
    q: str | None,
    kind: str | None,
    is_active: bool | None,
    level: str | None,
) -> list[DonorOut]:
    """LIB-DON-03: all matching donors in order, with their level of the current year."""
    values = usage.year_values(db, now.year)
    result: list[DonorOut] = []
    for donor in db.scalars(_donor_list_stmt(q, kind, is_active)):
        value = values.get(donor.id, ZERO)
        if level is None or level_of(value) == level:
            result.append(donor_out(donor, value))
    return result


def _count_donations(db: Session, donor_id: int, *, only_open: bool = False) -> int:
    stmt = sa.select(sa.func.count()).select_from(Donation).where(Donation.donor_id == donor_id)
    if only_open:
        stmt = stmt.where(Donation.status.in_(OPEN_STATUSES))
    return db.scalar(stmt) or 0


def history(db: Session, donor: Donor) -> HistoryOut:
    """LIB-DON-07."""
    receivings = db.execute(
        sa.select(Receiving.value, Receiving.received_on)
        .join(Donation, Donation.id == Receiving.donation_id)
        .where(Donation.donor_id == donor.id)
    ).all()
    per_year: dict[int, Decimal] = {}
    for row in receivings:
        per_year[row.received_on.year] = per_year.get(row.received_on.year, ZERO) + row.value
    first, last = date_range(row.received_on for row in receivings)
    return HistoryOut(
        donor_id=donor.id,
        donations=_count_donations(db, donor.id),
        open_donations=_count_donations(db, donor.id, only_open=True),
        copies_received=usage.donor_copies_received(db, donor.id),
        value_received=format_amount(sum((row.value for row in receivings), ZERO)),
        first_received_on=fmt_date(first),
        last_received_on=fmt_date(last),
        years=[DonorYearOut(year=y, value=format_amount(v), level=level_of(v)) for y, v in sorted(per_year.items())],
    )


class _WallEntry(NamedTuple):
    donor: Donor
    level: str

    @property
    def sort_key(self) -> tuple[int, str, int]:
        """Higher levels first, then by name, then by id."""
        return (-LEVEL_RANK[self.level], self.donor.name_key, self.donor.id)


def wall(db: Session, year: int) -> WallOut:
    """LIB-DON-34, LIB-DON-40."""
    values = usage.year_values(db, year)
    shown: list[_WallEntry] = []
    anonymous = 0
    donors = db.scalars(sa.select(Donor).where(Donor.id.in_(list(values)), Donor.merged_into_id.is_(None)))
    for donor in donors:
        level = level_of(values[donor.id])
        if level == LEVEL_NONE:
            continue
        if donor.anonymous:
            anonymous += 1
        else:
            shown.append(_WallEntry(donor, level))
    shown.sort(key=lambda entry: entry.sort_key)
    return WallOut(
        year=year,
        donors=[WallDonorOut(name=entry.donor.name, level=entry.level) for entry in shown],
        anonymous_count=anonymous,
    )
