"""Partners (LIB-ILL-01 to LIB-ILL-04)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.core.errors import Conflict, reference_not_found
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.ill.common import ill_not_found
from lms.ill.models import IllOutgoing, IllPartner, IllRequest
from lms.ill.schemas import PartnerOut, partner_out

_FEE_FIELDS = ("request_fee", "daily_late_fee")
# Statuses in which a request counts as open for a partner (LIB-ILL-04).
_OPEN_INCOMING = ("sent", "received", "on_loan")
_OPEN_OUTGOING = ("requested", "shipped")


def get_partner_or_404(db: Session, partner_id: int) -> IllPartner:
    partner = db.get(IllPartner, partner_id)
    if partner is None:
        raise ill_not_found("ill_partner", "Partner", partner_id)
    return partner


def require_partner(db: Session, partner_id: int) -> IllPartner:
    """A partner referenced from a request body: ``404 NOT_FOUND`` if missing (LIB-COM-29)."""
    partner = db.get(IllPartner, partner_id)
    if partner is None:
        raise reference_not_found("partner_id", partner_id)
    return partner


def require_active(partner: IllPartner) -> None:
    """LIB-ILL-03."""
    if not partner.is_active:
        raise Conflict(
            f"Partner {partner.code} is inactive", code="PARTNER_INACTIVE", details={"id": partner.id}
        )


def _shown(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: (format_amount(v) if k in _FEE_FIELDS else v) for k, v in fields.items()}


def _shown_change(name: str, change: dict[str, Any]) -> dict[str, Any]:
    """An ``{"old": ..., "new": ...}`` entry of the audit details, with amounts formatted."""
    if name not in _FEE_FIELDS:
        return change
    return {side: format_amount(value) for side, value in change.items()}


def create_partner(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    code: str,
    name: str,
    email: str,
    request_fee: Any,
    daily_late_fee: Any,
    max_outgoing: int,
) -> IllPartner:
    """LIB-ILL-01."""
    if db.scalar(sa.select(IllPartner.id).where(IllPartner.code == code)) is not None:
        raise Conflict("A partner with this code already exists", details={"field": "code"})
    partner = IllPartner(
        code=code,
        name=name,
        email=email,
        request_fee=request_fee,
        daily_late_fee=daily_late_fee,
        max_outgoing=max_outgoing,
        is_active=True,
    )
    db.add(partner)
    db.flush()
    record(
        db,
        at=now,
        event="ill_partner_created",
        actor_user_id=actor.id,
        entity_type="ill_partner",
        entity_id=partner.id,
        details=_shown(
            {
                "code": code,
                "name": name,
                "email": email,
                "request_fee": request_fee,
                "daily_late_fee": daily_late_fee,
                "max_outgoing": max_outgoing,
            }
        ),
    )
    return partner


def update_partner(
    db: Session, now: datetime.datetime, actor: User, partner: IllPartner, fields: dict[str, Any]
) -> IllPartner:
    """LIB-ILL-02. ``fields`` holds only the fields present in the request."""
    diff = changes({name: getattr(partner, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(partner, name, value)
    if diff:
        record(
            db,
            at=now,
            event="ill_partner_updated",
            actor_user_id=actor.id,
            entity_type="ill_partner",
            entity_id=partner.id,
            details={name: _shown_change(name, change) for name, change in diff.items()},
        )
    return partner


def open_outgoing_count(db: Session, partner_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(IllOutgoing).where(
        IllOutgoing.partner_id == partner_id, IllOutgoing.status.in_(_OPEN_OUTGOING)
    )
    return db.scalar(stmt) or 0


def open_incoming_count(db: Session, partner_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(IllRequest).where(
        IllRequest.partner_id == partner_id, IllRequest.status.in_(_OPEN_INCOMING)
    )
    return db.scalar(stmt) or 0


def counts(db: Session, partner_id: int) -> tuple[int, int]:
    """``open_incoming`` and ``open_outgoing`` (LIB-ILL-04)."""
    return open_incoming_count(db, partner_id), open_outgoing_count(db, partner_id)


def to_out(db: Session, partner: IllPartner) -> PartnerOut:
    incoming, outgoing = counts(db, partner.id)
    return partner_out(partner, incoming, outgoing)


def matches(partner: IllPartner, needle: str) -> bool:
    return needle in normalize(partner.code) or needle in normalize(partner.name)
