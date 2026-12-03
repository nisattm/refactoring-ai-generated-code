"""Resources and licenses (LIB-DIG-01 to LIB-DIG-14)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.catalog.models import Book
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.digital import state
from lms.digital.models import DigitalHold, DigitalLicense, DigitalResource
from lms.digital.queue import cancel_active_holds, close_open_sessions, move_queue
from lms.digital.rules import (
    CANCEL_RESOURCE_INACTIVE,
    DEFAULT_LOAN_DAYS,
    LICENSE_ACTIVE,
    LICENSE_CANCELLED,
    LICENSE_ENDED,
    LICENSE_PENDING,
    MAX_DATABASE_SEATS,
    MAX_EBOOK_COPIES,
    ORDER_STATUSES_FOR_LICENSE,
)
from lms.digital.schemas import (
    LicenseCreateIn,
    LicensePatchIn,
    LicenseRenewIn,
    ResourceCreateIn,
    ResourceOut,
    resource_out,
)
from lms.purchasing.models import PurchaseOrder

# Fields that only an ebook has.
_EBOOK_ONLY_FIELDS = ("book_id", "loan_days")
_BOOK_ID_EBOOK_ONLY = "book_id is only allowed for an ebook"
_LOAN_DAYS_EBOOK_ONLY = "loan_days is only allowed for an ebook"

_ENDS_ON_REQUIRED = "ends_on is required for a subscription"
_ENDS_ON_PERPETUAL = "a perpetual license has no ends_on"


def _problem(field: str, text: str) -> dict[str, str]:
    return {"field": field, "problem": text}


# --- resources -------------------------------------------------------------------------------


def counts_out(db: Session, resource: DigitalResource, now: datetime.datetime) -> ResourceOut:
    """LIB-DIG-04."""
    capacity = state.capacity_at(db, resource.id, now)
    if resource.kind == "ebook":
        in_use = state.active_loan_count(db, resource.id, now)
        available = state.free_copies(db, resource.id, now)
        waiting = state.waiting_count(db, resource.id)
    else:
        in_use = len(state.open_sessions(db, resource.id, now))
        available = state.free_seats(db, resource.id, now)
        waiting = 0
    return resource_out(resource, capacity=capacity, in_use=in_use, available=available, waiting_holds=waiting)


def _ebook_only_problems(book_id: int | None, loan_days: int | None) -> list[dict[str, str]]:
    """A database has no ``book_id`` and no ``loan_days``."""
    problems: list[dict[str, str]] = []
    if book_id is not None:
        problems.append(_problem("book_id", _BOOK_ID_EBOOK_ONLY))
    if loan_days is not None:
        problems.append(_problem("loan_days", _LOAN_DAYS_EBOOK_ONLY))
    return problems


def _unknown_book_problems(db: Session, book_id: int | None) -> list[dict[str, str]]:
    if book_id is not None and db.get(Book, book_id) is None:
        return [_problem("book_id", f"book {book_id} does not exist")]
    return []


def create_resource(db: Session, now: datetime.datetime, actor: User, body: ResourceCreateIn) -> DigitalResource:
    """LIB-DIG-01."""
    if body.kind == "database":
        problems = _ebook_only_problems(body.book_id, body.loan_days)
    else:
        problems = _unknown_book_problems(db, body.book_id)
    if problems:
        raise ValidationFailed(problems)
    loan_days = None
    if body.kind == "ebook":
        loan_days = body.loan_days if body.loan_days is not None else DEFAULT_LOAN_DAYS
    resource = DigitalResource(
        kind=body.kind,
        title=body.title,
        title_key=normalize(body.title),
        provider=body.provider,
        book_id=body.book_id,
        loan_days=loan_days,
        is_active=True,
        created_at=now,
    )
    db.add(resource)
    db.flush()
    state.audit(
        db,
        now,
        actor.id,
        "digital_resource_created",
        ("digital_resource", resource.id),
        kind=resource.kind,
        title=resource.title,
        provider=resource.provider,
        book_id=resource.book_id,
        loan_days=resource.loan_days,
    )
    return resource


def _update_problems(db: Session, resource: DigitalResource, fields: dict[str, Any]) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if resource.kind == "database":
        problems.extend(_ebook_only_problems(fields.get("book_id"), fields.get("loan_days")))
    else:
        if "loan_days" in fields and fields["loan_days"] is None:
            problems.append(_problem("loan_days", "loan_days must not be null for an ebook"))
        problems.extend(_unknown_book_problems(db, fields.get("book_id")))
    for name in ("title", "provider", "is_active"):
        if name in fields and fields[name] is None:
            problems.append(_problem(name, f"{name} must not be null"))
    return problems


def update_resource(
    db: Session, now: datetime.datetime, actor: User, resource: DigitalResource, fields: dict[str, Any]
) -> DigitalResource:
    """LIB-DIG-02, LIB-DIG-03."""
    problems = _update_problems(db, resource, fields)
    if problems:
        raise ValidationFailed(problems)

    # A database ignores a null ``book_id`` and ``loan_days``.
    values = {
        name: value
        for name, value in fields.items()
        if resource.kind != "database" or name not in _EBOOK_ONLY_FIELDS
    }
    old = {name: getattr(resource, name) for name in values}
    for name, value in values.items():
        setattr(resource, name, value)
    if "title" in values:
        resource.title_key = normalize(resource.title)
    diff = changes(old, {name: getattr(resource, name) for name in values})
    if diff:
        state.audit(db, now, actor.id, "digital_resource_updated", ("digital_resource", resource.id), **diff)
    if old.get("is_active", False) and not resource.is_active:
        _on_deactivated(db, now, actor.id, resource)
    return resource


def _on_deactivated(db: Session, now: datetime.datetime, actor_id: int, resource: DigitalResource) -> None:
    """LIB-DIG-03."""
    holds = db.scalars(state.active_hold_stmt(DigitalHold.resource_id == resource.id))
    cancel_active_holds(db, now, actor_id, holds, CANCEL_RESOURCE_INACTIVE)
    close_open_sessions(state.open_sessions(db, resource.id, now), now)


def resource_list_stmt(
    *, kind: str | None, is_active: bool | None, q: str | None, book_id: int | None
) -> sa.Select[tuple[DigitalResource]]:
    stmt = sa.select(DigitalResource).order_by(DigitalResource.title_key, DigitalResource.id)
    if kind is not None:
        stmt = stmt.where(DigitalResource.kind == kind)
    if is_active is not None:
        stmt = stmt.where(DigitalResource.is_active == is_active)
    if book_id is not None:
        stmt = stmt.where(DigitalResource.book_id == book_id)
    needle_text = q.strip() if q is not None else ""
    if needle_text:
        needle = normalize(needle_text)
        stmt = stmt.where(
            sa.or_(
                DigitalResource.title_key.contains(needle, autoescape=True),
                sa.func.lms_normalize(DigitalResource.provider).contains(needle, autoescape=True),
            )
        )
    return stmt


def license_calendar(
    db: Session, resource: DigitalResource, first: datetime.date, last: datetime.date
) -> list[tuple[datetime.date, int]]:
    """LIB-DIG-13."""
    licenses = state.licenses_of(db, resource.id)
    span = (last - first).days + 1
    days = (first + datetime.timedelta(days=offset) for offset in range(span))
    return [(day, sum(lic.copies for lic in licenses if lic.counts_on(day))) for day in days]


calendar = license_calendar


# --- licenses --------------------------------------------------------------------------------


def get_license_or_404(db: Session, license_id: int) -> DigitalLicense:
    return state.get_or_404(db, DigitalLicense, license_id, "digital_license")


def _copies_problem(resource: DigitalResource, copies: int) -> dict[str, str] | None:
    upper = MAX_EBOOK_COPIES if resource.kind == "ebook" else MAX_DATABASE_SEATS
    if not 1 <= copies <= upper:
        unit = "copies" if resource.kind == "ebook" else "seats"
        return _problem("copies", f"copies must be 1-{upper} {unit} for this resource")
    return None


def _ends_on_problems(model: str, starts_on: datetime.date, ends_on: datetime.date | None) -> list[dict[str, str]]:
    """A perpetual license has no ``ends_on``; a subscription needs one that is not before ``starts_on``."""
    if model == "perpetual":
        return [_problem("ends_on", _ENDS_ON_PERPETUAL)] if ends_on is not None else []
    if ends_on is None:
        return [_problem("ends_on", _ENDS_ON_REQUIRED)]
    if ends_on < starts_on:
        return [_problem("ends_on", "ends_on must not be before starts_on")]
    return []


def _check_order(db: Session, order_id: int | None, problems: list[dict[str, str]]) -> PurchaseOrder | None:
    if order_id is None:
        return None
    order = db.get(PurchaseOrder, order_id)
    if order is None:
        problems.append(_problem("order_id", f"purchase order {order_id} does not exist"))
    return order


def _require_order_status(order: PurchaseOrder | None) -> None:
    """LIB-DIG-06."""
    if order is not None and order.status not in ORDER_STATUSES_FOR_LICENSE:
        raise state.error(
            "INVALID_ORDER_STATUS",
            f"Purchase order {order.id} has status {order.status} and cannot be used for a license",
            id=order.id,
            status=order.status,
        )


def _license_audit(db: Session, now: datetime.datetime, actor_id: int, lic: DigitalLicense) -> None:
    state.audit(
        db,
        now,
        actor_id,
        "digital_license_added",
        ("digital_license", lic.id),
        resource_id=lic.resource_id,
        model=lic.model,
        copies=lic.copies,
        starts_on=lic.starts_on.isoformat(),
        ends_on=lic.ends_on.isoformat() if lic.ends_on is not None else None,
        cost=format_amount(lic.cost),
        order_id=lic.order_id,
    )


def add_license(
    db: Session, now: datetime.datetime, actor: User, resource: DigitalResource, body: LicenseCreateIn
) -> DigitalLicense:
    """LIB-DIG-05, LIB-DIG-06."""
    problems: list[dict[str, str]] = []
    if (problem := _copies_problem(resource, body.copies)) is not None:
        problems.append(problem)
    problems.extend(_ends_on_problems(body.model, body.starts_on, body.ends_on))
    order = _check_order(db, body.order_id, problems)
    if problems:
        raise ValidationFailed(problems)
    _require_order_status(order)
    lic = DigitalLicense(
        resource_id=resource.id,
        model=body.model,
        copies=body.copies,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        cost=body.cost,
        order_id=body.order_id,
    )
    db.add(lic)
    db.flush()
    _license_audit(db, now, actor.id, lic)
    move_queue(db, now, actor.id, resource)
    return lic


def _license_update_problems(
    resource: DigitalResource, lic: DigitalLicense, body: LicensePatchIn
) -> list[dict[str, str]]:
    fields = body.model_fields_set
    problems: list[dict[str, str]] = []
    if "copies" in fields and (problem := _copies_problem(resource, body.copies)) is not None:
        problems.append(problem)
    if "ends_on" in fields and body.ends_on is None and lic.model == "subscription":
        problems.append(_problem("ends_on", _ENDS_ON_REQUIRED))
    if "ends_on" in fields and body.ends_on is not None and lic.model == "perpetual":
        problems.append(_problem("ends_on", _ENDS_ON_PERPETUAL))
    return problems


def _check_license_status(
    lic: DigitalLicense, fields: set[str], new_ends_on: datetime.date | None, today: datetime.date
) -> None:
    """Which changes the status of the license allows; ``new_ends_on`` is the sent ``ends_on`` that is not null."""
    status = lic.status_on(today)
    if ("copies" in fields or "cost" in fields) and status != LICENSE_PENDING:
        raise state.error(
            "INVALID_LICENSE_STATUS",
            "copies and cost can only be changed while the license is pending",
            status=status,
        )
    if new_ends_on is None:
        return
    if status not in (LICENSE_PENDING, LICENSE_ACTIVE):
        raise state.error(
            "INVALID_LICENSE_STATUS",
            "ends_on can only be changed while the license is pending or active",
            status=status,
        )
    if new_ends_on < today or new_ends_on < lic.starts_on:
        raise ValidationFailed.single("ends_on", "ends_on must not be before today or before starts_on")


def update_license(
    db: Session, now: datetime.datetime, actor: User, lic: DigitalLicense, body: LicensePatchIn
) -> DigitalLicense:
    """LIB-DIG-10."""
    fields = body.model_fields_set
    resource = state.get_resource_or_404(db, lic.resource_id)
    problems = _license_update_problems(resource, lic, body)
    if problems:
        raise ValidationFailed(problems)
    new_ends_on = body.ends_on if "ends_on" in fields else None
    _check_license_status(lic, fields, new_ends_on, now.date())

    if "copies" in fields:
        lic.copies = body.copies
    if "cost" in fields:
        lic.cost = body.cost
    if new_ends_on is not None:
        lic.ends_on = new_ends_on
    db.flush()
    move_queue(db, now, actor.id, resource)
    return lic


def cancel_license(db: Session, now: datetime.datetime, actor: User, lic: DigitalLicense) -> DigitalLicense:
    """LIB-DIG-07."""
    status = lic.status_on(now.date())
    if status in (LICENSE_CANCELLED, LICENSE_ENDED):
        raise state.error("INVALID_LICENSE_STATUS", f"The license is {status}", status=status)
    lic.cancelled_on = now.date()
    state.audit(
        db,
        now,
        actor.id,
        "digital_license_cancelled",
        ("digital_license", lic.id),
        resource_id=lic.resource_id,
        cancelled_on=lic.cancelled_on.isoformat(),
    )
    return lic


def is_renewed(db: Session, lic: DigitalLicense) -> bool:
    """A license of the resource that is not cancelled starts the day after ``lic`` ends (LIB-DIG-11)."""
    if lic.ends_on is None:
        return False
    stmt = sa.select(DigitalLicense.id).where(
        DigitalLicense.resource_id == lic.resource_id,
        DigitalLicense.cancelled_on.is_(None),
        DigitalLicense.starts_on == lic.ends_on + datetime.timedelta(days=1),
    )
    return db.scalar(stmt.limit(1)) is not None


def renew_license(
    db: Session, now: datetime.datetime, actor: User, lic: DigitalLicense, body: LicenseRenewIn
) -> DigitalLicense:
    """LIB-DIG-11."""
    resource = state.get_resource_or_404(db, lic.resource_id)
    problems: list[dict[str, str]] = []
    order = _check_order(db, body.order_id, problems)
    if problems:
        raise ValidationFailed(problems)
    status = lic.status_on(now.date())
    ends_on = lic.ends_on
    if lic.model != "subscription" or ends_on is None:
        raise state.error("NOT_A_SUBSCRIPTION", "Only a subscription can be renewed")
    if status not in (LICENSE_ACTIVE, LICENSE_ENDED):
        raise state.error("INVALID_LICENSE_STATUS", f"The license is {status}", status=status)
    if is_renewed(db, lic):
        raise state.error("ALREADY_RENEWED", "The subscription was already renewed")
    starts_on = ends_on + datetime.timedelta(days=1)
    if body.ends_on < starts_on:
        raise ValidationFailed.single("ends_on", "ends_on must not be before the start of the renewal")
    _require_order_status(order)
    new = DigitalLicense(
        resource_id=lic.resource_id,
        model="subscription",
        copies=lic.copies,
        starts_on=starts_on,
        ends_on=body.ends_on,
        cost=body.cost,
        order_id=body.order_id,
    )
    db.add(new)
    db.flush()
    _license_audit(db, now, actor.id, new)
    move_queue(db, now, actor.id, resource)
    return new


def license_list(db: Session, resource_id: int, today: datetime.date, status: str | None) -> list[DigitalLicense]:
    """LIB-DIG-08."""
    items = state.licenses_of(db, resource_id)
    if status is not None:
        items = [lic for lic in items if lic.status_on(today) == status]
    return items


def expiring_licenses(db: Session, today: datetime.date, days: int) -> list[tuple[DigitalLicense, str]]:
    """LIB-DIG-12."""
    last = today + datetime.timedelta(days=days)
    stmt = (
        sa.select(DigitalLicense, DigitalResource.title)
        .join(DigitalResource, DigitalResource.id == DigitalLicense.resource_id)
        .where(DigitalLicense.model == "subscription", DigitalLicense.ends_on >= today, DigitalLicense.ends_on <= last)
        .order_by(DigitalLicense.ends_on, DigitalLicense.id)
    )
    return [
        (lic, title)
        for lic, title in db.execute(stmt).all()
        if lic.status_on(today) == LICENSE_ACTIVE and not is_renewed(db, lic)
    ]
