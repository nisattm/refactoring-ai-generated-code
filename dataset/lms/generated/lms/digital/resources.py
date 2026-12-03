"""Resources (LIB-DIG-01 to LIB-DIG-04, LIB-DIG-13).

The license operations live in ``lms.digital.licenses``; they are re-exported here because the API layer
reaches every resource and license operation through this module.
"""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.catalog.models import Book
from lms.core.errors import ValidationFailed
from lms.core.text import normalize
from lms.digital import state
from lms.digital.licenses import (
    add_license,
    cancel_license,
    expiring_licenses,
    get_license_or_404,
    license_list,
    renew_license,
    update_license,
)
from lms.digital.models import DigitalHold, DigitalResource
from lms.digital.queue import cancel_live_holds
from lms.digital.rules import DEFAULT_LOAN_DAYS
from lms.digital.schemas import ResourceCreateIn, ResourceOut, resource_out

__all__ = [
    "add_license",
    "calendar",
    "cancel_license",
    "counts_out",
    "create_resource",
    "expiring_licenses",
    "get_license_or_404",
    "license_list",
    "renew_license",
    "resource_list_stmt",
    "update_license",
    "update_resource",
]

_problem = state.field_problem

_EBOOK_ONLY = ("book_id", "loan_days")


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


def create_resource(db: Session, now: datetime.datetime, actor: User, body: ResourceCreateIn) -> DigitalResource:
    """LIB-DIG-01."""
    problems: list[dict[str, str]] = []
    if body.kind == "database":
        for name in _EBOOK_ONLY:
            if getattr(body, name) is not None:
                problems.append(_problem(name, f"{name} is only allowed for an ebook"))
    elif body.book_id is not None and db.get(Book, body.book_id) is None:
        problems.append(_problem("book_id", f"book {body.book_id} does not exist"))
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
        "digital_resource",
        resource.id,
        kind=resource.kind,
        title=resource.title,
        provider=resource.provider,
        book_id=resource.book_id,
        loan_days=resource.loan_days,
    )
    return resource


def update_resource(
    db: Session, now: datetime.datetime, actor: User, resource: DigitalResource, fields: dict[str, Any]
) -> DigitalResource:
    """LIB-DIG-02, LIB-DIG-03."""
    problems: list[dict[str, str]] = []
    if resource.kind == "database":
        for name in _EBOOK_ONLY:
            if fields.get(name) is not None:
                problems.append(_problem(name, f"{name} is only allowed for an ebook"))
            fields.pop(name, None)
    else:
        if "loan_days" in fields and fields["loan_days"] is None:
            problems.append(_problem("loan_days", "loan_days must not be null for an ebook"))
        if fields.get("book_id") is not None and db.get(Book, fields["book_id"]) is None:
            problems.append(_problem("book_id", f"book {fields['book_id']} does not exist"))
    for name in ("title", "provider", "is_active"):
        if name in fields and fields[name] is None:
            problems.append(_problem(name, f"{name} must not be null"))
    if problems:
        raise ValidationFailed(problems)

    old = {name: getattr(resource, name) for name in fields}
    for name, value in fields.items():
        setattr(resource, name, value)
    if "title" in fields:
        resource.title_key = normalize(resource.title)
    diff = changes(old, {name: getattr(resource, name) for name in fields})
    if diff:
        state.audit(db, now, actor.id, "digital_resource_updated", "digital_resource", resource.id, **diff)
    if old.get("is_active") is True and resource.is_active is False:
        _on_deactivated(db, now, actor.id, resource)
    return resource


def _on_deactivated(db: Session, now: datetime.datetime, actor_id: int, resource: DigitalResource) -> None:
    """LIB-DIG-03: cancel the live holds and close the open sessions."""
    cancel_live_holds(db, now, actor_id, "resource_inactive", DigitalHold.resource_id == resource.id)
    for session in state.open_sessions(db, resource.id, now):
        session.closed_at = now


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
    if q is not None and q.strip():
        needle = normalize(q.strip())
        stmt = stmt.where(
            sa.or_(
                DigitalResource.title_key.contains(needle, autoescape=True),
                sa.func.lms_normalize(DigitalResource.provider).contains(needle, autoescape=True),
            )
        )
    return stmt


def calendar(db: Session, resource: DigitalResource, first: datetime.date, last: datetime.date) -> list[tuple[datetime.date, int]]:
    """LIB-DIG-13."""
    licenses = state.licenses_of(db, resource.id)
    days: list[tuple[datetime.date, int]] = []
    day = first
    while day <= last:
        days.append((day, state.capacity_of(licenses, day)))
        day += datetime.timedelta(days=1)
    return days
