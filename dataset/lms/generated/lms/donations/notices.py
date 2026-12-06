"""Notifications to the member behind a donor (LIB-DON-41)."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.donations.models import Donation, Donor
from lms.notifications.service import notify_donation


def notify_donor(
    db: Session, now: datetime.datetime, donor: Donor | None, donation: Donation, kind: str, message: str
) -> None:
    """Notify the member of ``donor``; donors without a member are not notified."""
    if donor is None or donor.member_id is None:
        return
    notify_donation(db, now, donor.member_id, kind, message, donation_id=donation.id)
