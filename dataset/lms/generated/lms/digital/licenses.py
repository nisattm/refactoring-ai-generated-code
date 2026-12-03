"""Licenses (LIB-DIG-05 to LIB-DIG-12)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.digital import state
from lms.digital.models import DigitalLicense, DigitalResource
from lms.digital.queue import move_queue
from lms.digital.schemas import LicenseCreateIn, LicensePatchIn, LicenseRenewIn
from lms.purchasing.models import PurchaseOrder

ORDER_STATUSES_FOR_LICENSE = ("ordered", "partially_received", "received")

_problem = state.field_problem


def get_license_or_404(db: Session, license_id: int) -> DigitalLicense:
    return state.get_or_404(db, DigitalLicense, license_id, "license")


def _copies_problem(resource: DigitalResource, copies: int) -> dict[str, str] | None:
    upper = 100 if resource.kind == "ebook" else 500
    if not 1 <= copies <= upper:
        unit = "copies" if resource.kind == "ebook" else "seats"
        return _problem("copies", f"copies must be 1-{upper} {unit} for this resource")
    return None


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


def _insert_license(
    db: Session, now: datetime.datetime, actor: User, resource: DigitalResource, lic: DigitalLicense
) -> DigitalLicense:
    """Store a new license, audit it and let waiting holds use the new capacity."""
    db.add(lic)
    db.flush()
    state.audit(
        db,
        now,
        actor.id,
        "digital_license_added",
        "digital_license",
        lic.id,
        resource_id=lic.resource_id,
        model=lic.model,
        copies=lic.copies,
        starts_on=lic.starts_on.isoformat(),
        ends_on=lic.ends_on.isoformat() if lic.ends_on is not None else None,
        cost=format_amount(lic.cost),
        order_id=lic.order_id,
    )
    move_queue(db, now, actor.id, resource)
    return lic


def add_license(
    db: Session, now: datetime.datetime, actor: User, resource: DigitalResource, body: LicenseCreateIn
) -> DigitalLicense:
    """LIB-DIG-05, LIB-DIG-06."""
    problems: list[dict[str, str]] = []
    if (problem := _copies_problem(resource, body.copies)) is not None:
        problems.append(problem)
    if body.model == "perpetual":
        if body.ends_on is not None:
            problems.append(_problem("ends_on", "a perpetual license has no ends_on"))
    elif body.ends_on is None:
        problems.append(_problem("ends_on", "ends_on is required for a subscription"))
    elif body.ends_on < body.starts_on:
        problems.append(_problem("ends_on", "ends_on must not be before starts_on"))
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
    return _insert_license(db, now, actor, resource, lic)


def update_license(
    db: Session, now: datetime.datetime, actor: User, lic: DigitalLicense, body: LicensePatchIn
) -> DigitalLicense:
    """LIB-DIG-10."""
    fields = body.model_fields_set
    resource = state.get_resource_or_404(db, lic.resource_id)
    today = now.date()
    problems: list[dict[str, str]] = []
    if "copies" in fields and (problem := _copies_problem(resource, body.copies)) is not None:
        problems.append(problem)
    if "ends_on" in fields and body.ends_on is None and lic.model == "subscription":
        problems.append(_problem("ends_on", "ends_on is required for a subscription"))
    if "ends_on" in fields and body.ends_on is not None and lic.model == "perpetual":
        problems.append(_problem("ends_on", "a perpetual license has no ends_on"))
    if problems:
        raise ValidationFailed(problems)

    status = lic.status_on(today)
    if ("copies" in fields or "cost" in fields) and status != "pending":
        raise state.error("INVALID_LICENSE_STATUS", "copies and cost can only be changed while the license is pending", status=status)
    changes_ends = "ends_on" in fields and body.ends_on is not None
    if changes_ends and status not in ("pending", "active"):
        raise state.error("INVALID_LICENSE_STATUS", "ends_on can only be changed while the license is pending or active", status=status)
    if changes_ends:
        assert body.ends_on is not None
        if body.ends_on < today or body.ends_on < lic.starts_on:
            raise ValidationFailed.single("ends_on", "ends_on must not be before today or before starts_on")
    if "copies" in fields:
        lic.copies = body.copies
    if "cost" in fields:
        lic.cost = body.cost
    if changes_ends:
        lic.ends_on = body.ends_on
    db.flush()
    move_queue(db, now, actor.id, resource)
    return lic


def cancel_license(db: Session, now: datetime.datetime, actor: User, lic: DigitalLicense) -> DigitalLicense:
    """LIB-DIG-07."""
    status = lic.status_on(now.date())
    if status in ("cancelled", "ended"):
        raise state.error("INVALID_LICENSE_STATUS", f"The license is {status}", status=status)
    lic.cancelled_on = now.date()
    state.audit(
        db, now, actor.id, "digital_license_cancelled", "digital_license", lic.id,
        resource_id=lic.resource_id, cancelled_on=lic.cancelled_on.isoformat(),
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
    if lic.model != "subscription":
        raise state.error("NOT_A_SUBSCRIPTION", "Only a subscription can be renewed")
    if status not in ("active", "ended"):
        raise state.error("INVALID_LICENSE_STATUS", f"The license is {status}", status=status)
    if is_renewed(db, lic):
        raise state.error("ALREADY_RENEWED", "The subscription was already renewed")
    assert lic.ends_on is not None
    starts_on = lic.ends_on + datetime.timedelta(days=1)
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
    return _insert_license(db, now, actor, resource, new)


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
    result = []
    for lic, title in db.execute(stmt):
        if lic.status_on(today) == "active" and not is_renewed(db, lic):
            result.append((lic, title))
    return result
