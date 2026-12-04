"""Partners (LIB-ILL-01 to LIB-ILL-04)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.ill.common import count_rows, get_or_404, get_reference
from lms.ill.models import IllOutgoing, IllPartner, IllRequest
from lms.ill.rules import PARTNER_OPEN_INCOMING, PARTNER_OPEN_OUTGOING
from lms.ill.schemas import PartnerOut, partner_out

MONEY_FIELDS = ("request_fee", "daily_late_fee")


def get_partner_or_404(db: Session, partner_id: int) -> IllPartner:
    return get_or_404(db, IllPartner, partner_id, resource="ill_partner", label="Partner")


def require_partner(db: Session, partner_id: int) -> IllPartner:
    """A partner referenced from a request body: ``404 NOT_FOUND`` if missing (LIB-COM-29)."""
    return get_reference(db, IllPartner, "partner_id", partner_id)


def require_active(partner: IllPartner) -> None:
    """LIB-ILL-03."""
    if not partner.is_active:
        raise Conflict(
            f"Partner {partner.code} is inactive", code="PARTNER_INACTIVE", details={"id": partner.id}
        )


def _show(field: str, value: Any) -> Any:
    return format_amount(value) if field in MONEY_FIELDS else value


def _shown(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: _show(k, v) for k, v in fields.items()}


def _event(
    db: Session, now: datetime.datetime, actor: User, event: str, partner: IllPartner, details: dict[str, Any]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="ill_partner",
        entity_id=partner.id,
        details=details,
    )


def create_partner(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    code: str,
    name: str,
    email: str,
    request_fee: Decimal,
    daily_late_fee: Decimal,
    max_outgoing: int,
) -> IllPartner:
    """LIB-ILL-01."""
    if db.scalar(sa.select(IllPartner.id).where(IllPartner.code == code)) is not None:
        raise Conflict("A partner with this code already exists", details={"field": "code"})
    values = dict(
        code=code,
        name=name,
        email=email,
        request_fee=request_fee,
        daily_late_fee=daily_late_fee,
        max_outgoing=max_outgoing,
    )
    partner = IllPartner(**values, is_active=True)
    db.add(partner)
    db.flush()
    _event(db, now, actor, "ill_partner_created", partner, _shown(values))
    return partner


def update_partner(
    db: Session, now: datetime.datetime, actor: User, partner: IllPartner, fields: dict[str, Any]
) -> IllPartner:
    """LIB-ILL-02. ``fields`` holds only the fields present in the request."""
    diff = changes({name: getattr(partner, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(partner, name, value)
    if diff:
        shown = {k: {f: _show(k, v) for f, v in d.items()} for k, d in diff.items()}
        _event(db, now, actor, "ill_partner_updated", partner, shown)
    return partner


def open_incoming_count(db: Session, partner_id: int) -> int:
    """Incoming requests placed with the partner that are still open (LIB-ILL-04)."""
    return count_rows(db, IllRequest, IllRequest.partner_id == partner_id, IllRequest.status.in_(PARTNER_OPEN_INCOMING))


def open_outgoing_count(db: Session, partner_id: int) -> int:
    """Outgoing requests of the partner that are still open (LIB-ILL-04)."""
    return count_rows(
        db, IllOutgoing, IllOutgoing.partner_id == partner_id, IllOutgoing.status.in_(PARTNER_OPEN_OUTGOING)
    )


def counts(db: Session, partner_id: int) -> tuple[int, int]:
    """``open_incoming`` and ``open_outgoing`` (LIB-ILL-04)."""
    return open_incoming_count(db, partner_id), open_outgoing_count(db, partner_id)


def to_out(db: Session, partner: IllPartner) -> PartnerOut:
    incoming, outgoing = counts(db, partner.id)
    return partner_out(partner, incoming, outgoing)


def matches(partner: IllPartner, needle: str) -> bool:
    return needle in normalize(partner.code) or needle in normalize(partner.name)
